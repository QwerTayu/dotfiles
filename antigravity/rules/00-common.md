---
trigger: always_on
description: "全体の指示（git・Python・gws・Herdr・cctag など）"
---

<!-- agy（Antigravity CLI）に読ませる入口。本体は下で読み込むファイル。dotfiles の antigravity/rules/ にあり、setup.sh が ~/.gemini/config/rules/ にリンクする -->

これらの決まりは Claude Code 向けに書いたものを、Antigravity CLI（agy）にも読ませている。skill・hook・MCP・サブエージェントの名前（`recall`・`review-subagent`・`stack-diagram`・`mcp__...` など）は Claude Code のもので、agy では使えない。そこは読み飛ばし、同じ目的を agy の道具で果たす。

下の決まりのうち、次のものは agy では読み替える。下の本文とぶつかったら、ここを優先する。

- **コミットの署名**: `Co-Authored-By: Claude ...` は付けない（Claude の作業ではないため）。代わりに、コミットメッセージの最後に `Assisted-by: Antigravity CLI (agy)` の行を付ける。
- **push**: push の前に、push するコミットを並べて、会話でユーザーの答えをもらう。agy の許可の画面での許可を、ユーザーの返事の代わりにしない。
- **工数**: 記録しない（`50-worklog.md`）。
- **記録（作業ログ・ADR・knowledge・dream）**: 書く。agy の作業だとわかるようにする（`40-records.md`）。

@[全体の指示](~/dotfiles/claude/CLAUDE.md)
