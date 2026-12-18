#!/usr/bin/env python3
"""コンテキストが埋まってきたら、引き継ぎ資料を書かせて /clear を促し、/clear のあとに読み込ませる。

- `handoff.py stop`（Stop フック）：最後の応答の入力トークンが窓の CLAUDE_HANDOFF_PCT%（既定 70）を超えたら、
  そのセッションで 1 回だけ差し戻し、引き継ぎ資料を書いてユーザーに /clear を勧めるよう Claude に頼む。
  /clear を打つのはユーザー。Claude には打たせない（2026-12-16 にユーザーが決めた）。
  既定を 70% にしたのは、差し戻せるのがターンの終わりだけだから。40 万の窓の自動 compact は約 36.7 万で起き、
  80%（32 万）では余裕が 4.7 万しかなく、1 ターンでそれより多く増えるターンが本物の記録の 2.6% あった。
  70%（28 万）なら余裕は 8.7 万で、それを超えるターンは 0.6%（2026-12-18 にユーザーが決めた）。
- `handoff.py start`（SessionStart フック、matcher は clear|compact|resume）：同じ claude のプロセスで書かれた、まだ読んでいない
  引き継ぎ資料を done/ に移し、そのパスを渡して Read で読ませる（本文は渡さない）。

資料は、フォルダではなく、フックを動かしている claude のプロセス（pid と起動時刻）に結び付ける。/clear のあとも
プロセスは同じで、cwd は起動したフォルダに戻る（2026-12-17 に本物の claude で見た）。フォルダで探すと、
cd したあとの /clear で見つからず、同じフォルダの別のペインの資料を読み込ませてしまうため。
SessionStart には前のセッションの ID が渡ってこないので、セッション ID では結び付けられない。

窓の大きさ（20 万か 100 万か）はフックに渡ってこないので、statusline.sh が size/<セッション ID> に書き残したものを使う。
書き残しがない（statusline の出ない claude -p など）ときは何もしない。
自動の compact が起きる点（CLAUDE_CODE_AUTO_COMPACT_WINDOW。settings.json の env で 40 万にしてある）が窓より小さければ、
そちらを窓として数える。compact より先に引き継ぎ資料を書かせるため（2026-12-17 にユーザーが決めた）。
statusline の context_window_size は、この値を入れても 100 万のまま（2026-12-17 に本物の claude で見た）。
ほかに、20 万トークン以上の会話を約 55 分放置すると、入力なしで compact される（idleCompaction）。
これが差し戻しより先に来ないよう、settings.json の env で CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS を 34 万にしてある。
約 31 万トークンの claude を 1 時間放置して、既定では compact され、34 万では compact されないことを見た（2026-12-17）。

Stop フックが動く時点では、そのターンの最後の応答がまだ会話の記録に書かれていない。測るのは 1 回前の API の呼び出しの分で、
セッションの最初のターンでは何もしない（2026-12-16 に本物の claude で見た）。1 回分の遅れなので、判定には困らない。

置き場所は ~/.local/state/claude-handoff（CLAUDE_HANDOFF_DIR で変えられる）。
- size/<セッション ID>   窓の大きさ（statusline.sh が書く）
- asked/<セッション ID>  差し戻した印（1 セッション 1 回）
- docs/<日時>-<セッション ID>.md  引き継ぎ資料。読み込ませたら docs/done/ に移す
- pending/<プロセス>    差し戻したときに書く。中身は、そのプロセスの次の /clear で読み込ませる資料のパス
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

FRESH_SECONDS = 24 * 3600  # これより古い引き継ぎ資料は、/clear のあとでも読み込ませない
KEEP_SECONDS = 7 * 24 * 3600  # size/・pending/ を残す日数（asked/ は消さない）


def state_dir() -> Path:
    return Path(os.environ.get("CLAUDE_HANDOFF_DIR") or Path.home() / ".local/state/claude-handoff")


def threshold() -> float:
    try:
        return float(os.environ.get("CLAUDE_HANDOFF_PCT", "70"))
    except ValueError:
        return 70.0


def compact_window() -> int | None:
    """CLAUDE_CODE_AUTO_COMPACT_WINDOW のトークン数（"400000" か "400k"）。未設定・"auto"・読めない値なら None。"""
    v = (os.environ.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW") or "").strip().lower()
    try:
        n = int(float(v[:-1]) * 1000) if v.endswith("k") else int(v)
    except ValueError:
        return None
    return n if n >= 100_000 else None  # Claude Code は 10 万より小さい値を使わない


def owner_key() -> str | None:
    """このフックを動かしている claude のプロセスを表す名前（pid と起動時刻）。見つからなければ None。

    フックは claude の子として動く（2026-12-17 に見た）。sh -c を挟む場合に備えて、親とその親までを見て、
    実行ファイルの名前が claude のものを探す。それより上はたどらない（テストを claude の中で走らせたとき、
    外側の claude を拾わないため）。
    起動時刻を入れるのは、pid が別のプロセスに使い回されても取り違えないため。
    CLAUDE_HANDOFF_OWNER があれば、それを使う（テスト用）。「-」なら、見つからなかったことにする
    （テストを claude のすぐ下で走らせても、外側の claude を拾わないため）。
    """
    forced = os.environ.get("CLAUDE_HANDOFF_OWNER")
    if forced:
        return None if forced == "-" else forced
    pid = os.getppid()
    for _ in range(2):
        if pid <= 1:
            return None
        try:
            # lstart はロケールで形が変わる（ja_JP では「木 12/17 11:41:33 2026」の 4 語）ので、C にそろえる
            out = subprocess.run(["/bin/ps", "-o", "ppid=,lstart=,comm=", "-p", str(pid)],
                                 capture_output=True, text=True, timeout=5,
                                 env={**os.environ, "LC_ALL": "C"}).stdout.split()
        except (OSError, subprocess.SubprocessError):
            return None
        if len(out) < 7:  # ppid・起動時刻（5 語）・コマンド
            return None
        if os.path.basename(" ".join(out[6:])) == "claude":
            return re.sub(r"[^A-Za-z0-9]+", "-", f"{pid} {' '.join(out[1:6])}")
        pid = int(out[0])
    return None


def used_tokens(path: str) -> int | None:
    """会話の記録の、最後のメインの応答が読んだトークン数（入力・キャッシュの書き込み・読み込み）。

    compact（compact_boundary の行）のあとに応答がなければ None。compact の前の値は、もう今の使用量ではない。
    """
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    last = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"usage"' not in line and '"compact_boundary"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("subtype") == "compact_boundary":
                last = None
            elif e.get("type") == "assistant" and not e.get("isSidechain") and not e.get("isApiErrorMessage"):
                m = e.get("message")
                u = m.get("usage") if isinstance(m, dict) else None
                # <synthetic> は API エラーや中断のときに Claude Code が書く行。使用量が 0 で、今の使用量ではない。
                # <synthetic> でなくても使用量が 0 の行がある（12 月の記録で 13.7 万行のうち 6 行）ので、それも数えない
                if isinstance(u, dict) and m.get("model") != "<synthetic>" and any(u.get(k) for k in keys):
                    last = u
    if last is None:
        return None
    return sum(int(last.get(k) or 0) for k in keys)


def window_size(sid: str) -> int | None:
    try:
        return int((state_dir() / "size" / sid).read_text().strip())
    except (OSError, ValueError):
        return None


def prune(sid: str | None) -> None:
    """7 日より使っていない会話の size/・pending/ を消す。今の会話の印は消さず、時刻を新しくする。

    statusline は中身が同じなら size/ を書き直さないので、時刻を新しくしないと、7 日より長く続く会話の
    size/ が消える。asked/ は消さない。消すと、8 日ぶりに再開した会話がもう 1 回差し戻される
    （ほかの会話の Stop がその会話の印を消すため、時刻を新しくするだけでは防げない）。1 つ数十バイトで、
    増えても困らない。
    """
    now = time.time()
    for sub in ("size", "pending"):
        d = state_dir() / sub
        if not d.is_dir():
            continue
        for p in d.iterdir():
            try:
                if p.name == sid:
                    os.utime(p)
                elif now - p.stat().st_mtime > KEEP_SECONDS:
                    p.unlink()
            except OSError:
                pass


def add_mark(pending: Path, mark: str) -> None:
    """pending/ に印（skipped か compacted）を足す。両方そろったら、pending/ を消す。

    pending/ の 1 行目は資料のパス、2 行目からが印。
    - skipped: 差し戻したあと、ユーザーが /clear せずに次の入力をして、そのターンが終わった（mark_skipped）。
    - compacted: 差し戻したあと、compact された（start_context）。
    /clear を見送ったまま compact されたら、資料はもう今の会話の続きではない。消さないと、あとで別件の
    /clear をしたときに、古い資料を読み込ませてしまう（資料のファイルは docs/ に残る）。片方だけのうちは
    消さない。資料を書いているターンの中や、/clear の前に放置したときに compact されても、勧めたとおり
    /clear すれば資料を読み込ませる。
    """
    try:
        lines = pending.read_text().splitlines()
    except OSError:
        return
    if not lines:
        return
    marks = set(lines[1:]) | {mark}
    if {"skipped", "compacted"} <= marks:
        pending.unlink(missing_ok=True)
    else:
        pending.write_text("\n".join([lines[0], *sorted(marks)]) + "\n")


def mark_skipped(asked: Path) -> None:
    """差し戻したあと、/clear されずにふつうのターンが終わったら、この会話の pending/ に skipped の印を付ける。

    差し戻しの続きのターン（資料を書くターン）の Stop は stop_hook_active が true なので、ここには来ない。
    pending/ が、同じプロセスのあとの会話の資料を指しているときは付けない。
    """
    owner = owner_key()
    if not owner:
        return
    pending = state_dir() / "pending" / owner
    try:
        first = pending.read_text().splitlines()[:1]
        if first and first[0] == asked.read_text().strip():
            add_mark(pending, "skipped")
    except OSError:
        pass


def stop_reason(d: dict) -> str | None:
    """差し戻す理由。差し戻さないなら None。差し戻すときは印を付ける。"""
    sid, path = d.get("session_id"), d.get("transcript_path")
    if not sid or not path or not os.path.exists(path):
        return None
    asked = state_dir() / "asked" / sid
    if asked.exists():
        if not d.get("stop_hook_active"):
            mark_skipped(asked)
        return None
    size = window_size(sid)
    if size and compact_window():
        size = min(size, compact_window())
    tokens = used_tokens(path)
    if not size or tokens is None:
        return None
    pct = tokens * 100 / size
    if pct <= threshold():  # 「超えたら」。ちょうどでは差し戻さない
        return None
    # セッション ID は全部入れる。頭 8 文字だと、同じ分に差し戻した別のペインの資料と同じ名前になりうる
    out = state_dir() / "docs" / f"{datetime.now():%Y%m%d-%H%M}-{sid}.md"
    asked.parent.mkdir(parents=True, exist_ok=True)
    asked.write_text(str(out))
    owner = owner_key()
    if owner:
        pending = state_dir() / "pending" / owner
        pending.parent.mkdir(parents=True, exist_ok=True)
        pending.write_text(str(out))
        tell = "「/clear を打つと、この資料を読み込んだ新しい会話で続けられます」"
    else:  # claude のプロセスが見つからず、/clear のあとに資料を渡せない。自動で読み込むとは言わせない
        tell = "「/clear を打ったあと、このパスを伝えて読ませてください（自動では読み込まれません）」"
    return (
        f"コンテキストが {pct:.0f}%（{tokens:,} / {size:,} トークン）になった。このターンの続きとして、次の 3 つをする。\n"
        f"1. 引き継ぎ資料を {out} に Write で書く。この会話を見ていない次の Claude が、これだけを読んで続けられるように書く。"
        "見出しは「目的」「今の状態（終わったこと・ブランチ・worktree・コミット・PR）」「決めたことと理由」"
        "「残っていること（次にする順）」「ユーザーの答えを待っていること」「大事なファイル・コマンド・URL」"
        "「注意（失敗したこと・はまったこと・ユーザーの好み）」。当てはまらない見出しは省く。\n"
        "2. 工数を記録していない作業があれば、記録する。\n"
        f"3. 返事の最後に、引き継ぎ資料のパスと{tell}を伝える。"
        "/clear は自分で打たない（hc send などで送らない）。打つかどうかはユーザーが決める。"
    )


def start_context(d: dict) -> str | None:
    """/clear のあとに読み込ませる文。読み込ませる資料がなければ None。

    source が resume のとき（同じプロセスで別の会話に切り替えた）は、そのプロセスの pending/ を消す。
    compact のときは compacted の印を足す（/clear を見送った印とそろったら消える。add_mark）。
    """
    source = d.get("source")
    # サブエージェントの compact でも、親のセッション ID で SessionStart（compact）が動き、agent_id が付く
    # （2026-12-18 に本物の claude で見た）。本体の会話は compact されていないので、何もしない
    if source not in ("clear", "compact", "resume") or d.get("agent_id"):
        return None
    owner = owner_key()
    if not owner:
        return None
    pending = state_dir() / "pending" / owner
    try:
        lines = pending.read_text().splitlines()
    except OSError:
        return None
    if source == "resume":
        pending.unlink(missing_ok=True)
    elif source == "compact":
        add_mark(pending, "compacted")
    if source != "clear":
        return None
    raw = lines[0].strip() if lines else ""
    pending.unlink()  # 資料が書かれていなくても、次の /clear に持ち越さない
    doc = Path(raw)
    # 空（書きかけで落ちたなど）だと Path("") が今のフォルダになり、そこに done/ を作ってしまう。
    # stop が書いた docs/ の下の .md のファイルのときだけ使う
    if not raw or doc.parent != state_dir() / "docs" or doc.suffix != ".md" or not doc.is_file():
        return None
    try:
        if time.time() - doc.stat().st_mtime >= FRESH_SECONDS:
            return None
    except OSError:
        return None
    done = doc.parent / "done"
    done.mkdir(exist_ok=True)
    moved = done / doc.name
    doc.rename(moved)
    # 本文は入れず、パスだけを渡す。additionalContext は 1 万字を超えると先頭の 2,000 字に切られるため（R9）
    return (f"/clear の前の会話が、引き継ぎ資料を {moved} に残した。最初にこれを Read で全部読み、"
            "それを前提に、ユーザーの入力に答える。資料の「残っていること」は、頼まれるまで始めない。")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        d = json.load(sys.stdin)
        if mode == "stop":
            prune(d.get("session_id"))
            reason = stop_reason(d)
            if reason:
                print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
        elif mode == "start":
            ctx = start_context(d)
            if ctx:
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": ctx}},
                                 ensure_ascii=False))
        else:
            print("handoff.py: stop か start を付けて呼ぶ", file=sys.stderr)
    except Exception as e:  # フックの失敗で作業を止めない
        print(f"handoff.py: {type(e).__name__}: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
