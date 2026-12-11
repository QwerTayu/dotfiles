#!/usr/bin/env python3
"""Stop フック：確かめていないことを、確かめたように言って終えるのを 1 回差し戻す。

mistakes.md の「確かめていないことを、確かめたように言わない」（2026-10-17〜、20 日以上くり返した）を、
pstack の Prove It Works（完了と言う前に実物で確かめる）にならって形にした（2026-12-11）。

見分け方（大まかでよい。差し戻しは 1 回だけなので、外れても 1 往復で済む）：
- 最後の返事に「直りました・動きました・反映されました」などの完了の言葉がある。
- このターンでファイルを書き換え（Edit・Write など）、そのあとに確かめる呼び出し（Bash・Read・MCP など）が 1 つもない。
- 返事に「確かめていない・推測」とラベルがあれば、この形では差し戻さない（下の形で見る）。

もう 1 つの形（2026-12-11 にユーザーが追加）：「確かめていません」「試していません」と書いて終えるのも 1 回差し戻す。
確かめられるものは確かめてから報告する。確かめると戻せない操作になる（本番の DB を触るなど）、ユーザーの端末・権限が要る、
といった理由が書いてあれば差し戻さない。
"""

from __future__ import annotations

import json
import os
import re
import sys

CHANGE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
# 書き換えのあとに打っても「確かめた」に数えないもの（レビュー R12）。直ったかを見る操作ではない
BOOKKEEPING_TOOLS = {"TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "TaskOutput", "TaskStop"}
BOOKKEEPING_BASH = re.compile(r"\s*(?:cd\s+\S+|git\s+(?:-C\s+\S+\s+)?(?:add|commit|push)\b.*|\S*python3?\b.*worklog\.py\b.*|(?:tail|head)(?:\s+-\S+)*|true|:)?\s*")


def is_check(b: dict) -> bool:
    """書き換えのあとの呼び出しが、確かめる操作か。Bash は、つないだコマンドのどれかが記録・コミット以外なら確かめたとみなす。"""
    name = b.get("name", "")
    if name in CHANGE_TOOLS or name in BOOKKEEPING_TOOLS:
        return False
    if name == "Bash":
        cmd = (b.get("input") or {}).get("command", "")
        cmd = re.sub(r"<<-?\s*(['\"]?)(\w+)\1[\s\S]*?\n\s*\2(?=\s|$|\))", "", cmd)  # heredoc の本文（4 回目の確かめ役の指摘）
        cmd = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "''", cmd)  # 引用符の中の ; | 改行は、区切りではない
        cmd = re.sub(r"\d?>&\d|2>/dev/null", "", cmd)
        segs = [seg for seg in re.split(r"&&|\|\||[;|\n]", cmd) if seg.strip()]
        return not segs or not all(BOOKKEEPING_BASH.fullmatch(seg) for seg in segs)
    return True
CLAIM = re.compile(r"(?:直り|動き|反映され|解消し|解消され|通り|成功し|開き|表示され)ました"
                   r"|直った|動いた|動いています|動くようになり|反映されています|問題なく動|正しく動")
LABEL = re.compile(r"確かめていない|確かめていません|未確認|推測|試していない|試していません")
UNVERIFIED = re.compile(r"確かめていません|確かめていない|確かめられていません|未確認|試していません|試していない|動かしていません")
EXCUSE = re.compile(r"不可逆|戻せない|本番|課金|料金|ユーザーの(?:操作|端末|画面|権限|手元)|あなたの(?:操作|端末|画面|権限|手元)"
                    r"|権限がない|権限が要る|ログインが要る|手元にない|実機")


def is_prompt(e: dict) -> bool:
    """ユーザーの入力（ツールの結果ではないもの）か。"""
    if e.get("type") != "user" or e.get("isMeta"):
        return False
    c = (e.get("message") or {}).get("content")
    return isinstance(c, str) or (isinstance(c, list) and not any(b.get("type") == "tool_result" for b in c if isinstance(b, dict)))


def blocks(e: dict) -> list[dict]:
    c = (e.get("message") or {}).get("content")
    return [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def last_turn(entries: list[dict]) -> list[dict]:
    start = max((i for i, e in enumerate(entries) if is_prompt(e)), default=-1)
    return [e for e in entries[start + 1:] if e.get("type") == "assistant"]


def judge(turn: list[dict], last_message: str | None = None) -> str | None:
    """差し戻す理由。差し戻さないなら None。"""
    steps = [b for e in turn for b in blocks(e) if b.get("type") in ("text", "tool_use")]
    last_tool = max((i for i, b in enumerate(steps) if b["type"] == "tool_use"), default=-1)
    text = last_message if last_message is not None else "".join(b.get("text", "") for b in steps[last_tool + 1:] if b["type"] == "text")
    u = UNVERIFIED.search(text)
    if u and not EXCUSE.search(text):
        return (f"返事に「{u.group(0)}」とある。確かめられるものは、確かめてから報告する。"
                "確かめると戻せない操作になる（本番の DB を触るなど）、ユーザーの端末・権限が要るときだけ、"
                "その理由を書いてユーザーに聞く（preferences.md「自律と質」）。")
    m = CLAIM.search(text)
    if not m or LABEL.search(text):
        return None
    tools = [b for b in steps if b["type"] == "tool_use"]
    changed = [i for i, b in enumerate(tools) if b.get("name") in CHANGE_TOOLS]
    if not changed or any(is_check(b) for b in tools[changed[-1] + 1:]):
        return None
    return (f"返事に「{m.group(0)}」とあるが、最後にファイルを書き換えたあと、確かめる操作（コマンド・読み直し・画面）をしていない。"
            "実物で確かめてから言う。確かめられない理由（確かめると戻せない操作になる・ユーザーの端末や権限が要る）があるときだけ、"
            "理由を書いてユーザーに聞く"
            "（mistakes.md「確かめていないことを、確かめたように言わない」）。")


def load(path: str) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def main():
    try:
        d = json.load(sys.stdin)
        path = d.get("transcript_path")
        if d.get("stop_hook_active") or not path or not os.path.exists(path):
            return
        reason = judge(last_turn(load(path)), d.get("last_assistant_message"))
        if not reason:
            return
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            sys.dont_write_bytecode = True
            import asklog
            asklog.record(d, "verify", "block", "claim", reason)
        except Exception as e:
            print(f"verify.py: 記録できない：{type(e).__name__}: {e}", file=sys.stderr)
        print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
    except Exception as e:  # フックの失敗で作業を止めない
        print(f"verify.py: {type(e).__name__}: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()
