---
trigger: always_on
description: "工数の記録（agy では自分で記録しない）"
---

<!-- agy（Antigravity CLI）向けに直接書いた決まり（ほかのファイルは読み込まない）。dotfiles の antigravity/rules/ にあり、setup.sh が ~/.gemini/config/rules/ にリンクする -->

# 工数の記録

- agy は、工数（`~/Documents/task-management-data/logs/` の「## 工数」の表）を自分で記録しない。agy の会話は、1 時間以上動いていないと、Claude Code の `worklog.py` の sweep が会話の記録から時間を数え、「（agy）会話 xxxxxxxx」の行として足す（2026-12-10）。
- `worklog.py` を打たない。表を手で書き換えない。
- `30-mistakes.md` の「工数は依頼を渡したらすぐ書く」と、`20-preferences.md` の工数の表とコミットの項目は、agy には当てはまらない。この決まりを優先する。Stop フックの差し戻しも、agy にはない。
