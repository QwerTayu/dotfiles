# Git

- git の名前とメールアドレスは `~/.gitconfig.local`（非公開の `~/dotfiles-private/git/gitconfig.local` へのリンク）に書いてあり、`~/.gitconfig`（dotfiles の `git/gitconfig`）から `[include]` で読み込んでいる。
- `git config --global user.name` は include 先を読まないので、未設定のように空で返る。確かめるときは次のどちらかを使う。

  ```sh
  git config --global --includes user.name   # QwerTayu
  git config user.name                       # リポジトリの中で実行する
  ```

- メールアドレスも同じで、`~/.gitconfig.local` から gmail のアドレスが読まれる。
- 名前とメールアドレスは Personal（QwerTayu）、Organization ともに共通。
- `gh pr create` で PR を作るときは、ほかに指示がなければ `--assignee @me` を付けて自分（QwerTayu）を assign する。

# CLAUDE.md と AGENTS.md

- リポジトリやフォルダに CLAUDE.md を新しく作るときは、中身を `@AGENTS.md` の 1 行だけにし、決まりは AGENTS.md に書く。Claude 以外のエージェント（Codex・agy など）も同じ決まりを読めるようにするため。
- すでに AGENTS.md があれば、そこに書き足す。CLAUDE.md だけがあるところに書き足すときは、AGENTS.md に移してよいかをユーザーに聞く。

# Python

- Python は uv で管理する。`python3` は uv の Python（`~/.local/bin/python3`）で、Homebrew の Python は入れない。更新は `uv python upgrade`。
- numpy・Pillow などのライブラリは、`python3` に入れない（`uv pip install --system` などはしない）。skill のスクリプトなどが使うときは、`uv run --no-project --with numpy --with pillow python3 スクリプト.py` のように、打つたびに `--with` で足す。SKILL.md に `python3 scripts/...` とあっても、この形に直して打つ（2026-12-16）。
- Python 製の CLI は `uv tool install` で入れる。`brew bundle dump` で Brewfile に `uv "..."` の行として書き出され、新しい Mac では `brew bundle` が入れる。
- `brew install` する前に `brew deps <名前> | grep -E '^(python@|node|openjdk)'` で確かめる。Python（uv で管理）・node と java（mise で管理）が依存で入るなら、入れる前にユーザーに伝え、uv tool や mise の `npm:` で入れられないかを提案する（PreToolUse フック `claude/hooks/guard.py` も確かめて聞く）。

# gws

- `gws`（`~/.local/bin/gws`）は、実行したときのカレントディレクトリの `mise.local.toml` で Google アカウントを切り替える。scratchpad や `/tmp` に移動して実行すると既定のアカウントになり、検索が空になったり別のアカウントのデータを読んだりする。`gws` はリポジトリの中で実行し、ファイルを scratchpad に保存したいときは `--output` に scratchpad のパスを渡す。どのアカウントかは `gws auth status` の `user` で確かめられる。詳しくは `~/dotfiles/gws/readme.md`。

# Herdr アプリ

- ターミナルは Herdr アプリ（herdr-core の上で動く）を使う。herdr の TUI は 2026-11-26 にやめた（TUI のころの dotfiles は、ブランチ `herdr-tui` に残してある）。画面（space・タブ・layout・mod）は skill `herdr-app`、ターミナルと agent は skill `herdr-core`（`hc`）に従う。
- Herdr の端末で `~/Documents` の下が「Operation not permitted」になったら（権限が外れた）、直す前に tccd のログを取る。原因を追うため（`~/Documents/task-management-data/knowledge/herdr-full-disk-access.md`）。
  1. まず、さかのぼって残す。`mkdir -p ~/Library/Logs/herdr-tcc` のあと、`log show --last 3d --style compact --predicate 'process == "kernel" AND eventMessage CONTAINS "System Policy" AND eventMessage CONTAINS "/Users/icoca/Documents"' | sed -n 2p` で最初の拒否の時刻を出す。その 1 時間前から 10 分後までを `log show --start ... --end ... --style compact --predicate 'process == "tccd" OR (process == "kernel" AND eventMessage CONTAINS "System Policy")'` で `~/Library/Logs/herdr-tcc/first-<日時>.log` に保存する。tccd の記録は 1〜2 日で消えるので、気づいたらすぐ取る。
  2. メモリの記録も残す。権限が外れる直前に、メモリが足りなくなって macOS がプロセスを止めていたことがある（12-16。そのあと tccd・sandboxd が立ち上がり直していた）。何がメモリを使っていたかを、あとで調べられるようにする。
     - 止められたプロセス: 最初の拒否の 30 分前から拒否の時刻までを `log show --start ... --end ... --style compact --predicate 'eventMessage CONTAINS "OS_REASON_JETSAM"'` で `~/Library/Logs/herdr-tcc/jetsam-<日時>.log` に保存する。
     - そのときの使い方: `ls -t /Library/Logs/DiagnosticReports/JetsamEvent-*.ips` に、その時刻のレポートがあれば同じフォルダに写す。プロセスごとの使用量（rpages × pageSize）と largestProcess が入っている。12-14 のレポートでは OrbStack Helper の 1.3 GB が最大だった。レポートが書かれない日もある（12-16 はなかった）。
     - 今の使い方: `ps -axmo rss=,pid=,comm= | head -40 > ~/Library/Logs/herdr-tcc/mem-<日時>.txt`（使っている順。rss は KB）と `memory_pressure | tail -1 >> 同じファイル` で残す。
  3. 続けて、`log stream --level debug --style compact --predicate 'process == "tccd" OR (process == "kernel" AND eventMessage CONTAINS "System Policy")' > ~/Library/Logs/herdr-tcc/$(date +%Y%m%d-%H%M).log` を裏で（`run_in_background`）流す。
  4. `ls ~/Documents/task-management-data` を打って拒否させ、`pkill -f '[l]og stream --level debug'` で止める。パターンは `[l]og` と書く（`log stream` のままだと、pkill を打った自分のシェルのコマンドにも当たり、そのコマンドごと止まる。12-16）。
  5. 2 つのログの `herdr` と `deny` の行から、誰を責任者と見て何を返したかをユーザーに伝える。2 で残したメモリの記録から、止められたプロセスと、多く使っていたプロセスも伝える。そのあとで、フルディスクアクセスの Herdr Core と Herdr.app を、両方ともオフにしてからオンに戻してもらう（12-16 は Herdr Core だけでは直らず、Herdr.app も切り替えて直った）。読めるようになったら、分かったことを上の knowledge に足す。
- space を作る・並べ替える前に、`~/dotfiles/herdr/readme.md` を読む。名前の付け方、グループの表し方（見出しの space）、並べ替え方が書いてある。
- ブランチを切るときは、main のチェックアウトで `git switch -c` せず、`git worktree add ~/.herdr/worktrees/<repo>/<branch> -b <branch> origin/main` で worktree を切り、`herdr-app do space.new --name <短い名前> --folder <worktree> --focus false` で space にする。
- `hc` を打つ前に、core が動いているかを `ps -axo command | grep -q '[h]erdr-core hold'` で確かめる（アプリの中では `pgrep` が core を見つけられない）。止まっていたら自分では起動せず、ユーザーに Herdr アプリを開いてもらう（claude の中から起動した core は claude の環境変数を持ち、アプリで開く claude の会話が保存されなくなる）。
- アプリの設定ファイルを変えるときは、`~/.config/herdr-app/AGENTS.local.md` を先に読む（dotfiles でリンクしているファイルと、していないファイルがある）。
- セルフレビューや敵対的評価を頼まれたとき、code-review / security-review を使う前に、skill `review-subagent` に従う。

# ほかのエージェント（agy・Codex）

- この Mac では、Claude Code のほかに agy（Antigravity CLI、`/opt/homebrew/bin/agy`）と Codex CLI（`/opt/homebrew/bin/codex`）が使える。どちらも Claude 以外のモデルで動く。
- どちらも Claude Code と同じ決まりを読む（agy は `~/.gemini/config/rules/`、Codex は `~/.codex/AGENTS.md`。中身は dotfiles の `antigravity/`・`codex/`）。
- 頼むときは、ヘッドレス（`agy -p`・`codex exec`）を使わず、対話型で進める。既存の agy・Codex のペインに `hc send` で頼むか、新しいペインで立ち上げて頼み、`hc wait`・`hc read` で結果を読む（skill `herdr-core`。agy は 2026-12-08、Codex は 2026-12-14 に決めた）。
- レビューに使う手順は skill `review-subagent` にある。工数は `worklog.py` の sweep が足すので、Claude が書かなくてよい。

## 役割の分け方（2026-12-19 に決めた）

- 構想・設計・段取り（オーケストレーション）は Claude がする。実装は Codex に頼む。レビューは Claude・Codex・agy の 3 人に頼む。
- ブランチを切る作業（新しく作るもの・機能の追加）は Codex に頼む。main に直接コミットしてよい程度の小さい直し（設定の値・文書・Brewfile など）は、頼む手間の方が大きいので Claude が直す。
- Codex の報告は、そのまま信じない。テストと確かめのコマンドは Claude が打ち直す。差分を読むのはレビュー役に任せる。
- Codex は `codex --no-daemon -s workspace-write -a never` で worktree の中で起こし、承認の画面で止まらないようにする。終わりは `hc wait` で待つ（2026-12-17 に、止まった知らせを見落とした）。この sandbox からはコミットと `hc send` ができないので、頼む文に「コミットせず、分け方を書く」と入れ、Claude が確かめてコミットする（`Assisted-by: Codex CLI` を付ける）。Codex は頼まれた作業では `logs/` を書かず、報告に「決めたこと・分かったこと・残ったこと」を書く（`codex/AGENTS.md`）。Claude はそれを、行の頭に `（codex）` を付けて作業ログに写す。
- Codex の使用量の上限で、実装する側を切り替える。使った割合は `python3 -I ~/.claude/skills/review-subagent/scripts/codex-usage.py` で見る（`primary` が 5 時間の枠、`secondary` が週の枠。枠ごとに使った割合と戻る時刻が出る）。記録の最後の `rate_limits` をそのまま読まない。上限に達した直後の行は `limit_id` が `premium` で値が null になり、戻る時刻を過ぎた古い値も残っている（2026-12-21）。
  - 5 時間の枠が 85% を超えたら: 枠がすぐ戻るなら待つ。戻るまで時間がかかるなら、agy に続きを頼む。
  - 週の枠が 85% を超えたら: 週の枠が戻るまで、Claude（サブエージェント）で実装する。
- 実装したモデルは、自分の書いたコミットの主なレビュー役にしない（どのコミットを誰が書いたかは、`Assisted-by` の行で分かる）。途中で実装する側が替わったときは、Codex の枠が戻るのを待ち、3 人それぞれに、自分の書いていないコミットを重点的に見てもらう。待てないときは、空いた分を Claude のサブエージェントで埋め、そのことを結果に書く。
- レビューを後回しにするときは、worktree の一番上に `REVIEW-PENDING.md`（何を・誰が書いたか・Codex の枠が戻る時刻・頼むレビュー役）を書き、戻る時刻に CronCreate で 1 回だけの予約を入れる。会話が要約されたりセッションが終わったりしても、ファイルは残る。レビューが終わったら消す。同じリポジトリのどこかにこのファイルがあるあいだ、`guard.py` の `check_review_pending` が、そのリポジトリの PR の作成・ready・マージを全部止める。書き方は skill `review-subagent` の「後回しにする」にある（Git に無視させる、件ごとに節を分ける）。
- 2027-01-02 までは試しの期間とする。Codex に頼んだ実装の結果を、task-management-data の `knowledge/codex-evaluation.md` に 1 件 1 行で書く。

# cctag

- [cctag](https://github.com/TMLlaboratory/cctag) は Slack と手元の Claude Code / Codex CLI をつなぐツールで、この Mac では Spoke（`~/.local/bin/cctag-spoke`）を動かす。Hub は `wss://cctag.kumoi.net`。
- 設定は `~/.config/cctag/config.env`（`CCTAG_HUB_URL`・`CCTAG_SPOKE_TOKEN`・`CCTAG_OWNER_USER_ID`・`CCTAG_HERDR_BIN`）にあり、`cctag-spoke` は起動時にこれを自動で読む。環境変数が空でも設定が無いとは判断せず、まずこのファイルを見る。トークンをほかの場所（`.env` など）に複製しない。
- 使えるかを確かめるときは、`ps aux | grep '[c]ctag-spoke'` で Spoke が動いているかを見る。`cctag-spoke --help` はヘルプを出さずに Spoke として起動してしまうので打たない。
- Spoke は Hub ごとに 1 つしか動かせない（`~/.cctag/spoke-<Hub の URL>.lock` で排他）。起動する前に、同じ Hub の Spoke がほかで動いていないかを確かめる。
- NUTMEG の Hub（`wss://cctag-hub.iodine2.net`）には 2 つ目の Spoke をつなぐ。設定は `~/.config/cctag/nutmeg.env` で、launchd の `com.qwertayu.cctag-spoke-nutmeg` が `CCTAG_ENV_FILE` で読ませて起動する（ログは `~/Library/Logs/cctag-spoke-nutmeg.log`）。
- 起動したら、Slack のスレッドで `@cctag connect` を送って Claude Code が動いているターミナルにつなぐ。

# ブラウザの操作

- ブラウザは Cra（`brew install --cask cra`）を使う。Claude Code からブラウザを操作するときは、Claude in Chrome（`mcp__claude-in-chrome__*`）ではなく、Cra の CLI `cra`（skill `cra`）を使う。Claude in Chrome は、ユーザーがブラウザの中で Claude を呼ぶためだけに使う（2026-12-23）。
- `cra` と skill `cra`（`~/.claude/skills/cra`・`~/.agents/skills/cra`）は、Cra の設定（Settings > AI > Agents > Command line）が書き、Cra が更新のたびに書き直す。他人の skill の決まった入れ方（`skills.txt`）は通らないが、ユーザーが中身を見て使うと決めた（2026-12-23）。
- 操作を動画に録るときは、`cra tab_show` でタブを手前に出し、`screencapture -v -k -V <秒> -R x,y,w,h <ファイル>.mov` で録る（Herdr に画面収録の権限がある）。

# stack-diagram

- stack-diagram の画像（PNG）は、明るい配色（light）だけを作る。暗い配色（`-dark.png`）は、ユーザーが頼んだときだけ作る。`render_png.py` は既定で両方を書き出すので、`--single` を付けて明るい配色だけを撮る（2026-12-18）。
- stack-diagram で図を作ったあと、ギャラリーへの共有（Step 7）は提案しない。図は手元で使うだけにする（`share.py submit` は settings.json の `permissions.deny` でも止めている）。

# 他人の skill・plugin

- 他人の skill は `claude plugin install`・`gh skill install`（`add`）・`npx skills add` で直接入れない。`~/dotfiles/claude/skills.txt` に「`owner/repo path/to/skill コミット`」の 1 行を足し、`~/dotfiles/setup-agent-skills.sh` で入れる（非公開のリポジトリの skill は、名前を公開しないよう `~/dotfiles-private/claude/skills.txt` に書く）。スクリプトが一時フォルダに入れて `skillspector scan --no-llm`（NVIDIA/SkillSpector）で調べ、点数が 50 を超えたら入れない。中身を読んで入れてよいとユーザーが決めたら、`SKILL_SCAN_ALLOW="<名前>"` を付けて実行し直す。
- 点数が高い理由が、SkillSpector が読みきれなかったという指摘（AE1 の `static_parse_limit` など）のときは、読みきれなかったファイルを、サブエージェント（Sonnet）に分けて全行読ませる。1 人に 2000〜3000 行ほどを持たせ、ファイルが多ければ人数を増やす。頼むときは、全行を読むこと、コードを動かさないこと、通信・文字列からのコード実行・難読化・保存領域や環境の読み取り・決められた場所の外への書き込みを行番号つきで返すことを伝える。ファイルをまたぐところ（テンプレートに値を差し込む側、import 先）は自分で確かめ、結果を表にしてユーザーに見せてから、入れるかを聞く（2026-12-16。sprite-stacking で、63 点のうち 16 件がこの指摘だった）。
- hooks などがあって plugin でしか入れられないものは、先に clone して `skillspector scan <フォルダ> --no-llm` をかけ、結果と中身の要点をユーザーに見せてから入れる。
- `gh skill update` で更新した skill は調べ直されないので、更新したら `skillspector scan ~/.claude/skills/<名前> --no-llm` をかける。
- `guard.py` の `check_gh_skill`・`check_npx_skills`（止める）と `check_plugin`・`check_gh_skill_update`・`check_copy_skill`（聞く）が、この道を通らない入れ方を見る。`check_copy_skill` は、`git clone`・`gh repo clone`・`cp`・`mv`・`rsync`・`ln` で `~/.claude/skills` に直接置く形を見る（自作の skill へのリンクは除く）。
- 自作の skill のフォルダ（`~/Documents/personal/personal-agent-skills`・`personal-agent-skills-private` の `skills/`）に置くものは、guard は見ない。他人の skill をここに写したり clone したりしない。
