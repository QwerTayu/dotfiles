---
trigger: always_on
description: "Claude の記録（task-management-data）"
---

<!-- agy（Antigravity CLI）に読ませる入口。本体は下で読み込むファイル。dotfiles の antigravity/rules/ にあり、setup.sh が ~/.gemini/config/rules/ にリンクする -->

@[記録の書き方](~/dotfiles-private/claude/rules/records.md)

## agy で記録を書くとき

上の決まりと task-management-data の `AGENTS.md`「Claude の記録」のとおりに書く。そのうえで、agy の作業だとわかるようにする。将来ほかのエージェント（Codex など）を使うときも、同じ形で `codex:` を付ける。

- プロパティの `sessions` には、Claude Code のセッション ID ではなく `agy:<会話の ID>` と書く（例: `agy:a7202b46-53d5-4820-b773-ef5f84cf9b96`）。会話の ID は `agy conversations list` で見る（今の会話は、いちばん新しいもの）。`agy -r <ID>` で開き直せる。
- 作業ログ（`logs/YYYY-MM-DD.md` の `## <分野>`）の「したこと」には、行の頭に `（agy）` を付ける。ADR・knowledge の本文にも、agy で調べた・決めたことを書き添える。
- dream（毎晩の振り返り）は Claude Code の skill `dream` が書くので、agy は書かない。

