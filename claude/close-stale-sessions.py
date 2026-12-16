#!/usr/bin/env python3
"""Herdr のペインで開いたまま、長く使っていない Claude Code の会話を /exit で閉じる。

既定は閉じる候補を出すだけ。--apply を付けたときだけ /exit を送る（launchd は --apply で毎日動かす）。

- 対象は herdr-core の端末のうち、前に出ているプログラムが claude で、状態が idle か done のもの。
  作業中（working）や、許可を待っている（blocked）会話には送らない。
- 最後に使った時刻は、会話の記録（~/.claude/projects/*/<セッション ID>.jsonl）の中の、
  使った行（type が user・assistant の行と、/rename などのコマンドの行）の最後の timestamp。
  ファイルの更新日時や、ほかの system の行の時刻は使わない。herdr-core が再起動のあとに
  claude --resume で開き直したときや、Remote Control が切れたときに、人が触らなくても行が足されるため。
- herdr-core が止まっていたら、何もしない（hc に core を起動させない。dotfiles の CLAUDE.md）。
"""

import argparse
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HOME = Path.home()
HC = str(HOME / ".local/bin/hc")
PS = "/bin/ps"
SESSIONS = HOME / ".claude/sessions"  # ~/.claude-tmllab の sessions・projects もここへのリンク
PROJECTS = HOME / ".claude/projects"
ACTIVITY_TYPES = ("user", "assistant")  # 人か Claude がやり取りした行


def core_running() -> bool:
    """herdr-core が動いているか。実行ファイルが herdr-core で、サブコマンドが hold のプロセスを探す。

    コマンドの文字列に「herdr-core hold」が入っているかだけで見ると、ほかのプログラムの引数
    （rg 'herdr-core hold' など）にも当たる。実行ファイル（comm）を先に絞り、その引数の頭を見る。
    """
    procs = subprocess.run([PS, "-axo", "pid=,comm="], capture_output=True, text=True).stdout
    for line in procs.splitlines():
        pid, _, comm = line.strip().partition(" ")
        if not comm.endswith("/herdr-core"):
            continue
        args = subprocess.run([PS, "-o", "args=", "-p", pid], capture_output=True, text=True).stdout.strip()
        if args == f"{comm} hold" or args.startswith(f"{comm} hold "):
            return True
    return False


def hc_json(*args: str):
    out = subprocess.run([HC, *args, "--json"], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise RuntimeError(f"hc {' '.join(args)}: {out.stderr.strip()}")
    return json.loads(out.stdout)


def last_activity(transcript: Path) -> float | None:
    """記録の中で、使った行（user・assistant と、人が打ったコマンド）の最後の timestamp（UNIX 秒）。なければ None。"""
    last = None
    with transcript.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if '"timestamp"' not in line:
                continue
            try:
                row = json.loads(line)
                kind, ts = row.get("type"), row.get("timestamp")
            except (json.JSONDecodeError, AttributeError):
                continue
            # /rename・/model など、人が打ったコマンドは system の行（subtype が local_command）で残る
            used = kind in ACTIVITY_TYPES or (kind == "system" and row.get("subtype") == "local_command")
            if not used or not isinstance(ts, str):
                continue
            try:
                t = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
            if last is None or t > last:
                last = t
    return last


def session_of(pid: int) -> tuple[str | None, list[Path]]:
    """pid の会話のセッション ID と、その記録のファイル。同じ ID の記録が 2 つ以上のプロジェクトにあれば全部返す。"""
    info = SESSIONS / f"{pid}.json"
    if not info.exists():
        return None, []
    data = json.loads(info.read_text(encoding="utf-8", errors="replace"))
    sid = data.get("sessionId") if isinstance(data, dict) else None
    # 文字列でない・空・パスの区切りを含む ID は、記録を探さない（glob が別の場所に当たらないように）
    if not isinstance(sid, str) or not sid or any(c in sid for c in "/*?[]") or sid.startswith("."):
        return None, []
    return sid, sorted(PROJECTS.glob(f"*/{sid}.jsonl"))


def keys(addr: str, *names: str) -> None:
    subprocess.run([HC, "keys", addr, *names], capture_output=True, text=True, timeout=30, check=True)


PROMPT = "❯\xa0"  # 入力欄の頭。履歴に残った依頼の行は「❯」のあとがふつうの空白なので、NBSP で見分ける


def input_line(addr: str) -> str | None:
    """今の画面にある入力欄の中身（2 行以上あれば改行でつなぐ）。入力欄が見つからない・読めなければ None。

    入力欄は、すぐ上が罫線（─）の「❯ + NBSP」の行から、次の罫線の前までとみなす。
    hc read は既定で今の画面だけを読む（履歴は読まない）。入力欄がちょうど 1 つでなければ None にする。
    """
    r = subprocess.run([HC, "read", addr], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=30)
    if r.returncode != 0:
        return None
    lines = r.stdout.splitlines()
    starts = [i for i, l in enumerate(lines) if l.startswith(PROMPT) and i > 0 and lines[i - 1].startswith("─")]
    if len(starts) != 1:
        return None
    i = starts[0]
    box = [lines[i][len(PROMPT):]]
    for l in lines[i + 1:]:
        if l.startswith("─"):
            break
        box.append(l.strip())
    else:
        return None  # 下の罫線がない（画面の端で切れている）
    return "\n".join(box).rstrip()


IDLE_SECONDS = 30 * 60  # キーボードとマウスがこれだけ触られていないときだけ、端末に打つ


def user_idle_seconds() -> float:
    """Mac のキーボードとマウスが最後に触られてからの秒数（ioreg の HIDIdleTime）。読めなければ 0（触っている扱い）。"""
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4", "-r", "-k", "HIDIdleTime"],
                             capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0
    for line in out.splitlines():
        if '"HIDIdleTime"' in line:
            try:
                return int(line.rsplit("=", 1)[1].strip()) / 1e9
            except ValueError:
                return 0.0
    return 0.0


def someone_here() -> bool:
    """人が Mac を使っているか。使っていれば、打ったキーが人の入力と混ざりうるので、打たない。"""
    return user_idle_seconds() < IDLE_SECONDS


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def same_claude(addr: str, pid: int) -> bool:
    """前に出ているのが、打ち始めたときと同じ claude か。読めなければ False（別のプログラムかもしれない）。"""
    try:
        fg = hc_json("get", addr).get("foreground") or {}
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
        return False
    return fg.get("pid") == pid and fg.get("name") == "claude"


def erase_exit(addr: str, pid: int) -> bool:
    """打った /exit の 5 文字を Backspace で消す。前に出ているのが同じ claude だと確かめられたときだけ送る。"""
    if not same_claude(addr, pid):
        return False
    keys(addr, *["backspace"] * 5)
    return True


def undo_exit(addr: str, pid: int) -> str:
    """打った /exit を消す。入力欄がちょうど /exit で、前に出ているのが同じ claude のときだけ消す
    （ほかの形なら人の文字を、別のプログラムならそのプログラムを触りうるので、触らない）。"""
    try:
        if input_line(addr) == "/exit" and erase_exit(addr, pid):
            return "打った /exit は消した"
    except (OSError, subprocess.SubprocessError) as e:
        return f"打った /exit を消せなかった（{type(e).__name__}。手で確かめる）"
    return "打った /exit を消せるか確かめられなかったので、何も消さなかった（入力欄に /exit が残っているかもしれない。手で確かめる）"


def type_exit(addr: str, pid: int, still_stale) -> str:
    """入力欄に /exit を 1 文字ずつ打って Enter を押す。

    hc send は本文を <hc from=...> のメッセージとして届けるので、/exit がコマンドにならず会話のターンが進む。
    そのためキーで打つ。打ったあと入力欄が /exit だけでなければ閉じない。
    入力欄の末尾が自分の打った /exit だと確かめられたときだけ、その 5 文字を消す。
    """
    if someone_here():
        return "人が Mac を触り始めたので、何も打たなかった"
    before = input_line(addr)
    if before is None:
        # 入力欄が画面にない（選ぶ画面が出ている、など）。1 文字も打たない
        return "入力欄が画面に見つからないので、何も打たなかった"
    if before:
        # 下書きか、薄く出る提案の文字（画面では見分けられない）。下書きのカーソルが途中にあると、
        # /exit が下書きの途中に入って戻せないので、1 文字も打たない（中身はログに書かない）
        return "入力欄に文字がある（下書きか提案）ので、何も打たなかった"
    keys(addr, "/", "e", "x", "i", "t")
    time.sleep(1)
    line = input_line(addr)
    if line != "/exit":
        # 入力欄の中身（人の下書き）はログに書かない
        if line is not None and line.endswith("/exit"):
            if erase_exit(addr, pid):  # 下書きの後ろに足した 5 文字だけを消す
                return "入力欄に下書きがあったので、打った /exit を消した"
            return "入力欄に下書きがあったが、前のプログラムが変わったか確かめられず、何も消さなかった（手で確かめる）"
        # 末尾が /exit でない（打っているあいだに人が足した）・読めない。消すと人の文字を消しうるので、何も押さない
        return "入力欄が思った形にならなかったので、何も消さなかった（入力欄に /exit が残っているかもしれない。手で確かめる）"
    # 状態と記録を見てから打ち終えるまでに、会話が使われた・動き出した・許可を待ち始めたかもしれない。
    # Enter の直前に、状態・記録の時刻・入力欄を見直す
    try:
        d = hc_json("get", addr)
        now = (d.get("status") or {}).get("state")
        moved = (d.get("foreground") or {}).get("pid") != pid
        stale = still_stale()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as e:
        return f"Enter の前の見直しに失敗したので、Enter を押さなかった（{type(e).__name__}）。{undo_exit(addr, pid)}"
    if moved:
        # 別のプログラムにキーを送らない。claude の入力欄に残った /exit は、claude ごと終わっている
        return "打っているあいだに前のプログラムが変わったので、何も押さなかった"
    if now not in ("idle", "done"):
        return f"打っているあいだに状態が {now} に変わったので、Enter を押さなかった。{undo_exit(addr, pid)}"
    if not stale:
        return f"打っているあいだに会話が使われたので、Enter を押さなかった。{undo_exit(addr, pid)}"
    if input_line(addr) != "/exit":
        # 見直しのあいだに人が文字を足した。消すと人の文字を消しうるので、何も押さない
        return "見直しのあいだに入力欄が変わったので、何も押さなかった（入力欄に /exit が残っているかもしれない。手で確かめる）"
    keys(addr, "enter")
    for _ in range(20):
        time.sleep(0.5)
        if not alive(pid):
            return "closed"
    return "Enter を押したが、10 秒たっても claude が終わらない"


def handle(addr: str, apply: bool, limit: float, stamp: str) -> bool:
    """端末 1 つを見て、閉じる候補なら出すか閉じる。閉じたら True。"""
    d = hc_json("get", addr)
    fg = d.get("foreground") or {}
    state = (d.get("status") or {}).get("state")
    if fg.get("name") != "claude" or not fg.get("pid"):
        return False
    sid, transcripts = session_of(fg["pid"])
    if not transcripts:
        print(f"{stamp} {addr} 記録が見つからないので飛ばす（pid {fg['pid']}、セッション {sid}）")
        return False
    times = [t for t in map(last_activity, transcripts) if t is not None]
    last = max(times) if times else None  # どれか 1 つでも新しければ、使っている
    if last is None or last >= limit:  # ちょうど --days 日は、まだ閉じない
        return False
    days = (time.time() - last) / 86400
    label = f"{addr} {d.get('cwd')}（{days:.1f} 日前、セッション {sid}、{state}）"  # ID は claude --resume に貼れるよう全部出す
    if state is None:
        # hc が状態を持っていない（開き直したあと、claude が状態を知らせていない）。作業中か許可待ちかを見分けられない
        print(f"{stamp} {label}: 状態が分からないので送らない（手で閉じる）")
        return False
    if state not in ("idle", "done"):
        print(f"{stamp} {label}: 状態が {state} なので送らない")
        return False
    if not apply:
        print(f"{stamp} 候補 {label}")
        return False
    if someone_here():
        # 人が使っているあいだに打つと、人の入力と混ざる。今日は候補を出すだけにする
        print(f"{stamp} 候補 {label}: 人が {int(user_idle_seconds() // 60)} 分前に Mac を触ったので、閉じなかった")
        return False
    def still_stale() -> bool:  # Enter の直前に、記録を読み直して見る
        ts = [t for t in map(last_activity, transcripts) if t is not None]
        return bool(ts) and max(ts) < limit

    result = type_exit(addr, fg["pid"], still_stale)
    if result == "closed":
        print(f"{stamp} 閉じた {label}")
        return True
    print(f"{stamp} 閉じなかった {label}: {result}", file=sys.stderr)
    return False


def days_arg(text: str) -> float:
    """--days の値。nan・inf・負の数は断る（nan だと、どの会話も古く見える）。"""
    try:
        v = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"数ではない: {text}")
    if not math.isfinite(v) or v < 0:
        raise argparse.ArgumentTypeError(f"0 以上の有限の数にする: {text}")
    return v


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=days_arg, default=7, help="この日数より長く使っていない会話を閉じる（既定 7）")
    ap.add_argument("--apply", action="store_true", help="候補に /exit を送る（付けなければ出すだけ）")
    args = ap.parse_args()
    # launchd は標準出力と標準エラーを同じログに足す。標準出力がまとめて書かれると行の順番が入れ替わるので、1 行ずつ書く
    if hasattr(sys.stdout, "reconfigure"):  # テストで StringIO に向けているときは、ない
        sys.stdout.reconfigure(line_buffering=True)

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    if not core_running():
        print(f"{stamp} herdr-core が動いていないので、何もしない")
        return 0

    limit = time.time() - args.days * 86400
    closed = 0
    for term in hc_json("ls")["terminals"]:
        # agent では絞らない。claude が状態を知らせていない端末は、agent がシェルの名前（bash）になる。
        # claude かどうかは、handle が hc get の前に出ているプログラムで決める
        if term.get("state") != "live":
            continue
        addr = term["address"]
        if "/" in addr:  # 別のマシンの端末（nida/t3）。pid は向こうのもので、手元の記録とは合わない
            continue
        try:
            closed += handle(addr, args.apply, limit, stamp)
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as e:
            # ls のあとで端末が消えた・記録が壊れていた、など。この端末は飛ばし、残りを続ける
            print(f"{stamp} {addr} を飛ばした: {type(e).__name__}: {e}", file=sys.stderr)
    if args.apply:
        print(f"{stamp} {closed} 個を閉じた")
    return 0


if __name__ == "__main__":
    sys.exit(main())
