---
trigger: always_on
description: "工数の記録（agy では記録しない）"
---

<!-- agy（Antigravity CLI）に読ませる入口。本体は下で読み込むファイル。dotfiles の agents/gemini-rules/ にあり、setup.sh が ~/.gemini/config/rules/ にリンクする -->

# 工数の記録

- agy での作業は、工数（`~/Documents/task-management-data/logs/` の「## 工数」の表）に記録しない。記録に使う `worklog.py` は Claude Code の会話の記録しか読めず、agy の作業は数えられないため。
- `worklog.py` を打たない。表を手で書き換えない。
