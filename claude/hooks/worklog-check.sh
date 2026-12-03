#!/bin/bash
# Stop フック：記録していないターンの中でファイルを書き換えたかコミットしていたら、工数の記録を促す。
# 判断は task-management-data の scripts/worklog.py check がする（同じ範囲では 1 回だけ差し戻す）。
# 経緯：2026-12-01 に、コミットのない作業が続いたセッションで 1 日記録が漏れた（preferences/mistakes.md）。
# 2026-12-04 に、最初の返事で 1 回きりの差し戻しを使い切る問題を直し、判断を worklog.py に移した。

script="$HOME/Documents/task-management-data/scripts/worklog.py"
[ -f "$script" ] || exit 0
exec python3 -I "$script" check
