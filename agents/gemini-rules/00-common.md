---
trigger: always_on
description: "全体の指示（git・Python・gws・Herdr・cctag など）"
---

<!-- agy（Antigravity CLI）に読ませる入口。本体は下で読み込むファイル。dotfiles の agents/gemini-rules/ にあり、setup.sh が ~/.gemini/config/rules/ にリンクする -->

これらの決まりは Claude Code 向けに書いたものを、Antigravity CLI（agy）にも読ませている。skill・hook・MCP・サブエージェントの名前（`recall`・`review-subagent`・`stack-diagram`・`mcp__...` など）は Claude Code のもので、agy では使えない。そこは読み飛ばし、同じ目的を agy の道具で果たす。

@[全体の指示](~/dotfiles/claude/CLAUDE.md)
