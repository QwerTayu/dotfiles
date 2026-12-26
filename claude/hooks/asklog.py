"""Claude Code の確認の画面（ask）と、止めた操作（deny）を 1 行ずつ記録する。

- guard.py（PreToolUse）が ask・deny・allow を返したとき、guard.py が record() を呼ぶ。
- Claude Code 自身が確認の画面を出すとき（PermissionRequest）と、auto mode の分類器が止めたとき（PermissionDenied）は、
  settings.json のフックがこのファイルを直接動かす（`python3 -I asklog.py`）。記録するだけで、判定は返さない。
- 置き場所は ~/.local/state/claude-asks/asks.jsonl（git に入れない）。環境変数 CLAUDE_ASKLOG で替えられる（テスト用）。
- 秘密の値（guard.py の SECRETS に当たるもの）は伏せて書く。
- 書けなくても、作業は止めない（例外を外に出さず、何も出力しない）。集計は task-management-data の scripts/asks.py。
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # dotfiles の中に __pycache__ を作らない
try:
    import guard
except Exception:  # guard.py が壊れていても、記録だけはする
    guard = None

MAX = 2000  # 1 つの値に残す文字数（長いコマンドや本文で記録が膨らまないように）


def log_path() -> Path:
    return Path(os.environ.get("CLAUDE_ASKLOG") or Path.home() / ".local/state/claude-asks/asks.jsonl")


def mask(text: str) -> str:
    """秘密の値を「<伏せた: 種類>」に置き換える。"""
    if not guard or not text:
        return text
    for name, pat in guard.SECRETS:
        text = guard.re.sub(pat, lambda m: f"<伏せた: {name}>" if guard.is_secret(name, m) else m.group(0), text)
    return text


def clip(text: str) -> str:
    return text if len(text) <= MAX else text[:MAX] + f"…（{len(text) - MAX} 文字略）"


def describe(tool: str, inp: dict, cwd: str) -> dict:
    """何をしようとしたか（コマンド・パス・送り先など）を、集計しやすい形で返す。"""
    out = {}
    if tool == "Bash":
        cmd = inp.get("command", "")
        out["command"] = clip(mask(cmd))
        if inp.get("description"):
            out["description"] = clip(inp["description"])
        if guard:
            try:
                out["commands"] = guard.summarize(cmd, cwd)
                rm = [p for p, _ in guard.rm_targets(cmd, cwd) if os.path.isabs(p)]
                if rm:
                    out["rm"] = rm
                    out["rm_dirs"] = sorted({os.path.dirname(p) for p in rm})
            except Exception:
                pass
    elif inp.get("file_path") or inp.get("notebook_path"):
        p = inp.get("file_path") or inp.get("notebook_path")
        out["path"] = p
        out["dir"] = os.path.dirname(p)
    else:
        # MCP など：本文は入れず、送り先などの短い値だけを残す
        out["input"] = {k: clip(mask(v)) if isinstance(v, str) else v for k, v in inp.items()
                        if not (isinstance(v, str) and len(v) > 200) and not isinstance(v, (dict, list))}
    return out


def kind_of(tool: str) -> str:
    """Claude Code 自身の確認の種類（guard.py を通らないもの）。"""
    if tool == "Bash":
        return "bash"
    if tool.startswith("mcp__"):
        return "mcp:" + tool.split("__")[1]
    return tool.lower()


def record(d: dict, source: str, decision: str, kind: str, reason: str = "") -> None:
    """1 行を足す。d はフックに渡された JSON。"""
    try:
        tool = d.get("tool_name") or ""
        inp = d.get("tool_input") or {}
        cwd = d.get("cwd") or ""
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "source": source,  # guard / prompt（Claude Code の確認）/ auto（auto mode の分類器）
            "decision": decision,  # ask / deny / allow
            "kind": kind,
            "tool": tool,
            "session": d.get("session_id"),
            "cwd": cwd,
            "mode": d.get("permission_mode"),
            "transcript": d.get("transcript_path"),
            "agent": d.get("agent_id"),  # サブエージェントの中で動いたときだけ入る
            "tool_use_id": d.get("tool_use_id"),
            **describe(tool, inp, cwd),
        }
        if reason:
            entry["reason"] = clip(mask(reason))
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({k: v for k, v in entry.items() if v not in (None, "")}, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"asklog: {type(e).__name__}: {e}", file=sys.stderr)


def main():
    try:
        d = json.load(sys.stdin)
        event = d.get("hook_event_name")
        tool = d.get("tool_name") or ""
        if event == "PermissionRequest":
            record(d, "prompt", "ask", kind_of(tool))
        elif event == "PermissionDenied":
            record(d, "auto", "deny", kind_of(tool), d.get("reason") or "")
    except Exception as e:
        print(f"asklog: {type(e).__name__}: {e}", file=sys.stderr)
    # 何も出力しない：PermissionRequest で判定を返すと、確認の画面の動きが変わってしまう


if __name__ == "__main__":
    main()
