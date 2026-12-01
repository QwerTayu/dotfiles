#!/bin/bash
# Stop フック：git リポジトリで作業しているのに、今日の工数（task-management-data/logs）に
# このセッションの ID がなければ、Claude に記録を促す。差し戻すのは 1 セッションにつき 1 回だけ。
# 経緯：2026-12-01 に、コミットのない作業が続いたセッションで 1 日記録が漏れた（preferences/mistakes.md）。

input=$(cat)
read -r sid cwd active < <(printf '%s' "$input" | python3 -I -c '
import json, sys
d = json.load(sys.stdin)
print(d.get("session_id", ""), d.get("cwd", "") or ".", "1" if d.get("stop_hook_active") else "0")
')

[ "$active" = "1" ] && exit 0
[ -z "$sid" ] && exit 0
git -C "$cwd" rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 0

log="$HOME/Documents/task-management-data/logs/$(date +%F).md"
grep -qF "$sid" "$log" 2>/dev/null && exit 0

marker_dir="$HOME/.cache/claude-worklog-check"
mkdir -p "$marker_dir"
[ -e "$marker_dir/$sid" ] && exit 0
touch "$marker_dir/$sid"

cat <<'JSON'
{"decision": "block", "reason": "このセッションの作業が、今日の工数（~/Documents/task-management-data/logs/）にまだ記録されていない。~/.claude/rules/worklog.md に従って、渡し終えた依頼の分を記録してから終える。記録するほどの作業がなければ（質問に答えただけなど）、そのまま終えてよい。"}
JSON
exit 0
