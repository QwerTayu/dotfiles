<!-- Codex CLI に読ませる全体の決まり。dotfiles の codex/AGENTS.md にあり、setup.sh が ~/.codex/AGENTS.md にリンクする。設定（config.toml）は dotfiles-private の codex/ にある -->

# 全体の決まり（Codex）

これらの決まりは Claude Code 向けに書いたものを、Codex CLI にも読ませている。Codex の AGENTS.md にはほかのファイルを読み込む書き方がないので、本体は下のファイルにある。

## 最初に読むファイル

会話の最初の作業に入る前に、次のファイルを全部読む。書いてあることは、この AGENTS.md と同じ重さの決まりとして守る。

1. `~/dotfiles/claude/CLAUDE.md`: 全体の指示（git・Python・gws・Herdr・cctag など）
2. `~/dotfiles-private/claude/rules/environment.md`: ユーザーの環境（端末・ネットワーク）
3. `~/Documents/task-management-data/preferences/preferences.md`: 作業の好み
4. `~/Documents/task-management-data/preferences/mistakes.md`: 過去のミスと決まり
5. `~/dotfiles-private/claude/rules/records.md`: 記録（作業ログ・ADR・knowledge）の書き方

読めないファイルがあっても止まらず、読めなかったことをユーザーに伝えて続ける。

## Codex での読み替え

上のファイルのうち、次のものは Codex では読み替える。上のファイルの本文とぶつかったら、ここを優先する。

- **Claude Code の道具**: skill・hook・MCP・サブエージェントの名前（`recall`・`review-subagent`・`stack-diagram`・`mcp__...` など）は Claude Code のもので、Codex では使えない。そこは読み飛ばし、同じ目的を Codex の道具で果たす。
- **フックによる強制**: mistakes.md の「強制」の行にあるフック（`guard.py`・`verify.py`・`worklog-check.sh`）は、Codex では動かない。止めてくれるものがないので、決まりの文を自分で守る。
- **コミットの署名**: `Co-Authored-By: Claude ...` は付けない（Claude の作業ではないため）。代わりに、コミットメッセージの最後に `Assisted-by: Codex CLI` の行を付ける。
- **push**: push の前に、push するコミットを並べて、会話でユーザーの答えをもらう。Codex の許可の画面での許可を、ユーザーの返事の代わりにしない。
- **工数**: 自分では記録しない。Codex の会話は、1 時間以上動いていないと、Claude Code の `worklog.py` の sweep が会話の記録から時間を数え、「（codex）会話 xxxxxxxx」の行として足す。`worklog.py` を打たず、`~/Documents/task-management-data/logs/` の「## 工数」の表を手で書き換えない。preferences.md と mistakes.md にある工数の決まりは、Codex には当てはまらない。
- **Claude から頼まれた作業では、記録を書かない**: 依頼が Claude Code から届いたとき（`hc send` で届いた依頼、依頼文に依頼元の terminal が書いてあるもの）は、`logs/`・`adr/`・`knowledge/` のファイルを書かない。かわりに、終わりの報告（報告のファイルがあればそこ）に「決めたこと（理由つき）」「分かったこと（試して違ったことを含む）」「残ったこと」を書く。依頼した側の Claude が、それを作業ログに写す。頼まれたブランチに作業と関係ない記録のコミットが混ざるのを防ぎ、Codex しか知らないことを落とさないため（2026-12-19）。下の決まりは、ユーザーが Codex を直接使うときのもの。
- **記録（作業ログ・ADR・knowledge）**: ユーザーが直接使うときは書く。書く前に `~/Documents/task-management-data/AGENTS.md` の「Claude の記録」を読み、その形（プロパティ、`## <分野>（<テーマ>）` の下の `### したこと` など）に合わせる。Codex の作業だとわかるようにする。
  - プロパティの `sessions` には、`codex:<セッションの ID>` と書く。セッションの ID は `codex resume` の一覧で見る。
  - 作業ログ（`logs/YYYY-MM-DD.md` の `## <分野>`）の「したこと」には、行の頭に `（codex）` を付ける。ADR・knowledge の本文にも、Codex で調べた・決めたことを書き添える。
  - dream（毎晩の振り返り）は Claude Code が書くので、Codex は書かない。
  - 書いたら、そのターンのうちに自分の変更だけをコミットする（`git commit -- <書いたファイル>`）。書きかけのまま残すと、Claude Code の `worklog.py` がそのファイルを書けずに止まる（2026-12-15 に 2 回止まった）。push は上の「push」に従い、ユーザーの答えをもらってからにする。
