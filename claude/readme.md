# Claude Code のアカウントをフォルダごとに分ける

`claude` と打つだけで、起動したフォルダに合わせて、個人のアカウントと TMLlab のチームのアカウントを使い分ける。
設定・skill・会話の履歴・memory は、どちらのアカウントでも共通。

## 仕組み

- **`claude.sh` を通して起動する。** `claude.sh` を `~/.local/bin/claude` にリンクし（`setup.sh`）、brew の `/opt/homebrew/bin/claude` より先に見つかるようにする。
  `gws.sh` と同じやり方。Herdr アプリや hc が PATH から `claude` を探して起動するときも、これを通る。
- **アカウントは、起動したフォルダの `mise.local.toml` で決める。** `[env]` の `CLAUDE_ACCOUNT` が `"lab"` なら TMLlab、
  `"me"` か、書いていなければ個人。ほかの値はエラーにする。
  `mise.local.toml` はサブフォルダにも効き、近いフォルダの値が勝つ。ファイルは dotfiles に入れていない。
  - `lab`: `~/Documents/TMLlaboratory`（研究室）だけ。
  - 書いていない（個人）: `~/Documents/personal`・`~/Documents/nutmeg`・`~/Documents/nut`・`~/dotfiles`・`~/Documents/task-management-data`・`~` など、それ以外のすべて。
  - 2026-12-10 に、個人の Max を契約したので、既定を TMLlab から個人に変えた。

  ```toml
  # ~/Documents/TMLlaboratory/mise.local.toml
  [env]
  CLAUDE_ACCOUNT = "lab"
  ```

  新しく作った `mise.local.toml` は、`mise trust` するまで読まれず、書いていないのと同じ（個人）になる。
  読むときは、足りないツールを入れないようにしている（`MISE_EXEC_AUTO_INSTALL=0`）。mise が失敗したときは、警告を出して個人で起動する。
- **worktree の中では、元のリポジトリの設定を読む。** worktree は `~/.herdr/worktrees/<repo>/<branch>` にあり、上のフォルダの外になるため。
  元のリポジトリは `git rev-parse --git-common-dir` で探す。
- **TMLlab は、設定フォルダを `~/.claude-tmllab` に分ける**（`CLAUDE_CONFIG_DIR`）。個人は、ふだんどおり `~/.claude`。
  どちらも `/login` で入るので、claude.ai のコネクタ（Gmail・Calendar・Claude Docs など）が使え、ログイン情報も自動で更新される。
  - `setup-token` のトークン（`CLAUDE_CODE_OAUTH_TOKEN`）で入る方法は、claude.ai のコネクタが読み込まれなかったのでやめた。
  - `/login` で 1 つのログイン情報を切り替える方法は、上書きされて戻すたびにログインし直すことになるので使わない。
- **`~/.claude-tmllab` の中身の多くは、`~/.claude` へのリンク。** `claude.sh` が、TMLlab で起動するたびに張る（足りなければ足す）。
  - リンクするもの: `CLAUDE.md`・`settings.json`・`statusline.sh`・`keybindings.json`・`history.jsonl`（入力の履歴）・`paste-cache`（その中の貼り付けの本文）・
    `projects`（会話の履歴と memory）・`plans`・`file-history`・`rules`・`skills`・`plugins`・`agents`・`commands`・`output-styles`・`agent-memory`・
    `sessions`（動いている claude の名簿）
  - `sessions` は、claude が起動したときに `<PID>.json` などを書き、終わったら消す名簿で、会話の中身は入っていない。
    cctag（Slack から claude につなぐ）や claude 同士の連絡（`ListAgents`）は `~/.claude/sessions` しか読まないので、共通にして TMLlab の claude も見えるようにする。
    ファイル名は PID なのでアカウントの間でぶつからず、claude が消すのは、もう動いていない PID の記録だけ。
  - フォルダのもの（`projects` など）は、`~/.claude` にまだなければ作ってからリンクする。TMLlab の側で先に作られると、分かれてしまうため。
    ファイル（`keybindings.json` など）は、`~/.claude` にあるときだけリンクする。
  - リンクしないもの: ログイン情報、組織ごとの設定（`policy-limits.json`・`remote-settings.json`）、`sessions` 以外の動いている間の状態（`daemon` など）、キャッシュ
  - リンクは、`~/.claude` の先（dotfiles など）まで辿った行き着く先に張る。リンクのリンクにしたとき、TMLlab の claude が設定を書いて、
    `~/.claude/settings.json`（dotfiles へのリンク）をふつうのファイルに置き換えたことがあるため。
  - リンクのはずの所にふつうのファイルがあると、`claude.sh` は警告を出して、そのファイルを残す。
    中身を `~/.claude` の同じ名前のものに移してから消し、もう一度起動すると、リンクに戻る。
- **自分で足した MCP は、`~/.claude.json` から写す。** `~/.claude.json` の `mcpServers` は、ログインしているアカウントの情報と同じファイルにあるのでリンクできない。
  `claude.sh` が TMLlab で起動するたびに、`~/.claude-tmllab/.claude.json` の `mcpServers` を `~/.claude.json` と同じにする。
  MCP を足すときは、個人のフォルダ（`~/Documents/personal` の下）で `claude mcp add --scope user` する。
  - TMLlab の側で足した MCP は、次に起動したときに消える。
  - OAuth で入る MCP（Slack など）のログインは、アカウントごとに別。TMLlab の側でも 1 回ずつ入り直す。
  - フォルダごとの設定（`.claude.json` の `projects`。フォルダを信頼するかどうかなど）は写さないので、TMLlab の側でもう一度聞かれる。
- **1 回だけ別のアカウントで起動するときは、`--me` か `--lab` を付ける。** フォルダの設定より優先される。
  片方の利用上限に達して、リセットされるまでもう片方で続けたいときなど（どちら向きでも使える）。

  ```sh
  claude --me              # TMLlab のフォルダで、個人のアカウントで新しく始める
  claude --me --resume     # 今の会話を個人で続ける（/exit してから、同じフォルダで）
  claude --lab --resume    # 個人のフォルダの会話を、TMLlab で続ける
  ```

  この 2 つは `claude.sh` が取り除いてから claude に渡す（`--` より後ろは見ない）。
  引数がまるごと `--me` / `--lab` なら、どこにあっても取り除くので、プロンプトとして `--me` だけを渡したいときは `claude -- --me` と打つ。その claude にだけ効き、claude の中で動くコマンドには伝わらない。
  Herdr アプリが agent を開き直すとき（`claude --resume <ID>`）も付かないので、フォルダのアカウントに戻る。
  `/login` で入り直しても切り替えられるが、`~/.claude-tmllab` のログイン情報が上書きされ、戻すときにまたログインし直すことになるので使わない。
- **アカウントが決まるのは起動したときだけ。** 動いている claude の中でフォルダを移っても変わらない。
  切り替えたいときは `/exit` して、別のフォルダで起動し直す（会話を続けるなら `claude --resume`。会話の一覧はフォルダごとなので、元のフォルダで打つ）。

## TMLlab のアカウントに入る（最初の 1 回だけ）

1. `~/Documents/TMLlaboratory` の中で `claude` を起動する。
2. `/login` を打ち、TMLlab のアカウントで入る。ログイン情報は `~/.claude-tmllab` の側に入り、個人のログイン情報は変わらない。
3. `/status` で組織を、`/mcp` で claude.ai のコネクタが出ているかを見る。

## フック

settings.json から `claude/hooks/` のスクリプトを呼ぶ。dotfiles の main のチェックアウト（`~/dotfiles`）を指すので、worktree で直したものはマージするまで効かない。

| フック | スクリプト | すること |
|---|---|---|
| PreToolUse（Bash・Write・Edit） | `guard.py` | 決まりに反するコマンドを打つ前に止める（下の表） |
| PreToolUse（送信系の MCP：Slack・Gmail・Calendar） | `guard.py` | 確認の画面に、渡された引数を全部（宛先などを先に）出す |
| PermissionRequest（全部） | `asklog.py` | Claude Code 自身が確認の画面を出すときに、何を聞かれたかを記録する（判定は返さない） |
| PermissionDenied（全部） | `asklog.py` | auto mode の分類器が止めた操作と理由を記録する |
| Stop | `worklog-check.sh` | 記録していないターンでファイルを書き換えたかコミットしていたら、工数の記録を 1 回促す |
| Stop | `verify.py` | ファイルを書き換えたあと確かめずに「直りました」などと書いて終えたら、1 回差し戻す（下の「確かめずに完了と言うのを差し戻す」） |
| Stop | `handoff.py stop` | コンテキストが窓の 70% を超えたら、そのセッションで 1 回だけ差し戻し、引き継ぎ資料を書かせて /clear を勧めさせる（下の「引き継ぎ資料」） |
| SessionStart（`clear\|compact\|resume`） | `handoff.py start` | /clear のあと、同じ claude のプロセスが書いた資料のパスを渡して読ませる。compact・resume では、資料の印を片付ける |

### 引き継ぎ資料（handoff.py）

コンテキストが埋まる前に、引き継ぎ資料を書かせて /clear を勧めさせる。/clear はユーザーが打ち、Claude には打たせない（2026-12-18）。

- 窓は、モデルの窓と、settings.json の env で 40 万に固定した自動 compact の点（`CLAUDE_CODE_AUTO_COMPACT_WINDOW`）の小さい方。70% は `CLAUDE_HANDOFF_PCT` で変えられる。
- 窓を env にしたのは、フックがこの値を読めるようにするため（設定の `autoCompactWindow` はフックに渡らない）。env の値は `/autocompact` より優先されるので、`/autocompact` で窓を変えることはできない。画面に「CLAUDE_CODE_AUTO_COMPACT_WINDOW is set and takes precedence」と出る（2026-12-18 に見た）。
- 放置したときの compact は、env の `CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`（34 万）で、差し戻す点より上に回す。
- 置き場所は `~/.local/state/claude-handoff/`（`CLAUDE_HANDOFF_DIR` で変えられる）。資料は `docs/`、読み込んだ資料は `docs/done/` に移る。`size/`・`asked/`・`pending/` はフックの印なので、settings の allow は `docs/` だけを許す。
- テストは `python3 -I claude/hooks/handoff_test.py`。

### 確認の画面と止めた操作の記録（asklog.py）

どんな確認（ask）が何回出たか、何を止めた（deny）かを、あとで集計できるように 1 行ずつ残す（2026-12-09）。

- 置き場所は `~/.local/state/claude-asks/asks.jsonl`（git に入れない）。集計は task-management-data の `scripts/asks.py`。
- 記録するもの：時刻・`source`（`guard`：guard.py の判定、`prompt`：Claude Code 自身の確認、`auto`：auto mode の分類器が止めた）・`decision`（ask・deny・allow）・`kind`（guard.py の決まりの種類 `rm`・`push`・`gh`・`brew`・`send`・`secret` など、または `bash`・`write`・`edit`・`mcp:<サーバー>`）・道具・セッション・フォルダ・コマンドかパス（rm なら消すパスとその親のフォルダ）・理由。MCP は本文を入れず、送り先などの短い値だけ。
- 秘密の値（guard.py の `SECRETS` に当たるもの）は「<伏せた: 種類>」にして書く。
- 記録に失敗しても、guard.py の判定と確認の画面の動きは変わらない。PermissionRequest のフックは何も出力しない（判定を返すと、確認の画面の動きが変わるため）。
- 確認の画面でユーザーが許したか断ったかは、フックでは分からない（公式の文書にそのイベントがない）。集計のとき、セッションの記録（transcript）でその呼び出しが実行されたかを見て推定する。settings の deny のルールで止めたものは、フックが呼ばれないので記録されない。
- テストは `python3 -I -B claude/hooks/asklog_test.py`。guard_test.py も、テストの判定が本物の記録に入らないよう、記録の先を一時ファイルに向けている（環境変数 `CLAUDE_ASKLOG`）。

`guard.py` が見るもの。決まりの文（CLAUDE.md・`~/.claude/rules/mistakes.md`）は残し、フックは読み落としたときの備えにする。

| 見るもの | 決まり | 当たったら |
|---|---|---|
| heredoc の本文に同じ区切りの heredoc があるか、区切りの行が多すぎるか | mistakes.md（2026-10-17 に `~/.gitconfig.local` を上書きした） | 止める |
| API キー・トークン・秘密鍵・パスワード入りの URL（Bash・Write・Edit） | mistakes.md（秘密の値をコマンドに通さない） | 止める |
| `herdr-core hold` を打つ、core が動いていないのに `hc` を打つ | CLAUDE.md（Herdr アプリ） | 止める |
| `/tmp` や scratchpad で `gws` を打つ | CLAUDE.md（gws） | 止める |
| レビューを後回しにしたリポジトリでの PR の作成・ready・マージ（`gh pr`・`gh api`。判定は表の下） | CLAUDE.md（レビューを後回しにするとき） | `check_review_pending` が該当する印のパスをすべて出して止める |
| レビューの印がある worktree を `git worktree remove` で消す | CLAUDE.md（レビューを後回しにするとき） | `check_worktree_remove` が `--force` の有無にかかわらず止める |
| main のチェックアウトで `git switch -c`・`checkout -b`（一時の場所に作った試しのリポジトリは除く） | CLAUDE.md（Herdr アプリ） | 止める |
| `cat`・`head`・`grep`・`sed` などが、秘密の場所（`~/.config/cctag`・`~/.config/gws*`・`client_secret*.json`・`.env`・`~/.ssh` の鍵・`~/.aws`・`~/.config/gh` など）や、それを含むフォルダを読む | 読んだ中身は会話と記録に入る（2026-12-11） | 読む場所を出して聞く |
| `git diff`・`git log`・`git show` に `--output` が付く | settings の allow で聞かずに通るが、`--output` はファイルを書く（2026-12-11） | ユーザーに聞く |
| `brew install` が Python・node・java を依存で入れる | CLAUDE.md（Python） | ユーザーに聞く |
| `rm` の消し先が、一時の場所（`/tmp`・`/var/folders`・scratchpad・レビュー役の worktree）の外にあり、戻せない。変数で読めない | settings の `Bash(rm *)` の代わり。戻せるもの（gitignore 済みの作り直せる生成物 `node_modules`・`.wrangler`・`dist` など、コミット済みで変更のないもの）は聞かない（2026-12-11、pstack の「元に戻せる作業は聞かない」）。このセッションで作ったもの（`SessionMade`）も聞かない。作ったとみなすのは、git で管理しておらず、作られた時刻がセッションの始まり（最後のコンパクションより後）より後で、作った証拠があるものだけ。証拠は、Write が新しく作ったと返したパスと、成功した Bash の書き込み先（`>`・`touch`・`mkdir`・`tee`・`cp`/`mv` の行き先・`git clone` の行き先）。名前が出てきただけのもの、Edit や `sed -i` で書き換えただけのもの、失敗・拒否した呼び出しは数えない。サブエージェントが打ったときは、サブエージェントの会話の記録（`<セッション ID>/subagents/agent-<ID>.jsonl`）も見る（2026-12-26。メインの記録だけを見ていて、自分で作った試しのファイルを消すたびに聞いていた） | 消し先とその場所（git の中か外か）を出して聞く |
| `git branch -D`（`--delete --force` も）と `git checkout -- <ファイル>` | settings の `Bash(git branch -D*)`・`Bash(git checkout -- *)` の代わり（2026-12-26）。サブエージェントの一時のブランチ（`worktree-agent-<16 進>`）だけを消すときと、一時の場所の作業ツリーの中で変更を捨てるときは聞かない。片付けの確認が 25 時間止めたことがある | 消すブランチか、変更を捨てるファイルを出して聞く |
| 確認の画面が出るコマンド（上の 2 つと、下の `git push`・`gh pr`・`gh issue`）に description がない | 確認の画面で何をするかが分かるように | 止めて、description を付けて打ち直させる |

- `check_review_pending` は、コマンドを打つリポジトリの全 worktree の一番上に `REVIEW-PENDING.md` があるか調べる。PR 番号やブランチ、`--head` では絞らない。
  - `cd` 先が確かでも、宛先が書いてあるとき（または graphql で宛先を絞れないとき）はフックの開始場所のリポジトリの印も宛先と照合する。宛先が書いていないときは、移動前のリポジトリは調べない。`env -C`（`--chdir`）、`uv run --directory`、`mise exec`・`mise x` の `-C`（`--cd`）の移動先も調べる。
  - `cd` 先が分からないときはフックの開始場所も調べる。さらに `~/.herdr/worktrees/` の下を深さ 4 まで探す（ブランチ名に `/` が入るため）。宛先を絞れなければ、どこかに印があれば止める。
  - `gh pr create`（別名 `new`）・`ready`・`merge` が対象。ヘルプ（`--help`・`-h`）、`ready --undo`、`merge --disable-auto` は止めない。`=false` を付けた場合は例外にならない。
  - 宛先は PR の URL、`-R`・`--repo`、`GH_REPO` の順に見る。`GH_REPO` はコマンド直前に代入した値か、export されて `env -u`・`env -i` で消されていない値だけを使う。
  - 宛先が書いてあれば、別の場所から打ってもフックの開始場所と Herdr 配下の印を探す。印のある worktree のすべての remote と宛先が違うと分かれば、その印では止めない。owner/repo の大文字と小文字の違いと末尾の `.git` は無視する。`create` と `new` は宛先を変えても手元の変更を PR にできるので、手元の印では必ず止める。
  - `gh api` は `POST repos/<owner>/<repo>/pulls` と `PUT repos/<owner>/<repo>/pulls/<番号>/merge` を見る。メソッドの指定がなくてもフィールドか `--input` があれば POST とみなす。`{owner}`・`{repo}` は手元のリポジトリを調べる。宛先が書いてあれば、手元・フックの開始場所・Herdr 配下の印を remote と照合する。
  - `gh api graphql` は `createPullRequest`・`mergePullRequest`・`markPullRequestReadyForReview`・`enablePullRequestAutoMerge` が本文にあるときに、手元・フックの開始場所・Herdr 配下に印があれば止める。本文を読めないときは手元とフックの開始場所の印だけを見て、Herdr 配下の印には当てはめない（印がなければ確認の画面に任せる）。GET・HEAD は対象外。
- `check_worktree_remove` は `cd`・`git -C` を踏まえて削除先の一番上を見る。パスがそのまま worktree に当たらないときは、`git worktree list` からパスの末尾（区切り単位）が引数に合う worktree も全部見る。印は Git が無視するので、`--force` なしでも消えてしまう。削除先や一覧を読み取れないときは Herdr 配下に印があれば止める。
- 秘密の場所を読む判定（`check_secret_read`）は、`cat` などの読むコマンドの形だけを見る。`python3 -c "open(...)"`・`node -e`・`source`・`.` のように、別のプログラムの中で読む形は見分けられない（PR #21 の確かめ役の 10。決まりの文が頼り）。
- テストは `python3 -I -B claude/hooks/guard_test.py`（`-B` で `__pycache__` を作らない）。決まりを足したら、テストも足す。
- テストに偽のトークンを書くときは、文字列をつないで作る（そのまま書くと、このフックが Write を止める）。
- `mistakes.md` の各項目の「強制」の行に書いた関数（`guard.py` の `check_heredoc` など）が本当にあるかを、`guard_test.py` の `RuleTable` が確かめる。関数の名前を変えたら、`mistakes.md` も直す。

### 確かめずに完了と言うのを差し戻す（verify.py）

`mistakes.md` の「確かめていないことを、確かめたように言わない」を、pstack の Prove It Works にならって形にした（2026-12-11）。

- 最後の返事に完了の言葉（「直りました」「動きました」「反映されました」など）があり、このターンの最後の Edit・Write のあとに、ほかのツールの呼び出し（Bash・Read・MCP など）が 1 つもなければ、1 回だけ差し戻す。返事に「確かめていない」「推測」などのラベルがあれば差し戻さない。
- 返事に「確かめていません」「試していません」などがあり、理由（確かめると戻せない操作になる・本番・ユーザーの端末や権限が要る など）が書いていなければ、1 回差し戻す。確かめられるものは確かめてから報告させるため（2026-12-11 にユーザーが追加）。過去 5045 ターンでは 577 ターン（11%）が当たった。
- 書き換えのあとの `git add`・`git commit`・`git push`、`worklog.py`、TodoWrite・Task 系は、「確かめた」に数えない（直ったかを見る操作ではないため）。
- 2 回目（`stop_hook_active`）は差し戻さない。差し戻したことは asklog に `source: verify` で記録する。
- 2026-12-11 に過去 300 セッション・5038 ターンに当てたところ、当たったのは 11 ターンだった。見分けは大まかなので、拾えるのはこの形のミスだけ。
- テストは `python3 -I -B claude/hooks/verify_test.py`。
- コマンドは、正規表現ではなくシェルの構文（引用符・heredoc・`$( )`・`for` や `if`・`timeout` などの前置き・`bash -c`・`cd`）を読んで見る。引用符の中の文字（`grep 'git push'` など）はコマンドとみなさない。引用符が閉じていないなど、読み取れないときは、文字だけを見て、push か gh の書き込みらしければ聞く。
  中身の分からないコマンド（`$f` や、パイプで渡した bash など）があるときは、push か gh の書き込みらしい語が同じコマンドにあれば聞く。
  読めないもの：Python などのスクリプトの中から打つ push、スクリプトのファイルの中の push、`ssh` の先で打つ push、git とシェルの alias。
- フックの中で例外が出たときは、何も止めずに通す（作業を止めないため）。ただし、下の 4 つ（外へ出す操作）は聞く。
- guard.py が聞くときは、理由のあとに「このコマンドの中身」として、サブコマンドを数えて日本語で並べる（例：`cd（移動） 1 つ、rm（消す） 1 つ、git commit 1 つ`）。
- 外へ出す操作（下の 4 つ）は、settings の ask のルールを外し、guard.py だけで聞いて、確認の画面に説明を出す。settings のルールが当たると、確認の画面はルールのものになり、guard.py の説明が出ないため（2026-12-04 に画面で確かめた）。
  フック自体が動かないときは、理由で変わる。guard.py のファイルがないときは、python3 が終了コード 2 で終わるので、Bash・Write・Edit・送信が全部止まる。python3 がない、guard.py に構文エラーがある、時間切れのときは、Bash と送信だけが止まる（`"onFailure": "block"`）。Write・Edit には付けず、Claude が guard.py を直せるようにしてある。2026-12-04 に、構文エラーの guard.py で Bash が止まり Write が通ることを確かめた。
  - `git push`：どのリポジトリのどのブランチを、どこへ送るか（`HEAD`・`src:dst`・`+`・`:dst` の refspec も読む）。送るコミットの数と一覧（8 件まで）、Co-Authored-By 付きの数、強制 push かどうか。削除、タグ、`--all`・`--mirror`、upstream がないときは、それぞれそう書く。リポジトリが読めないときは件数を出さない。
    task-management-data（`~/Documents/task-management-data` から `QwerTayu/task-management-data` へ）のふつうの push は、聞かずに許可する（`permissionDecision: "allow"`。auto モードの判断でも止めない）。許すのは決めた書き方だけで、push は main へ・オプションは `-q`・`-u` など、一緒に打ってよいのは、このリポジトリの中の `pull`・`add`・`commit`・`status`・`log` と、ファイルを読み書きしない `cd`・`echo`・`tail` など。強制・削除・タグの push、ほかのリポジトリへの操作、前置きの環境変数や `git -c`、リダイレクトでの書き込み、それ以外のコマンドが入っているときは、これまでどおり聞くか、ふつうの判断に任せる（PR #17 のレビューで、名前だけで許していた穴を見つけた）。ほかのセッションも工数や作業ログを頻繁に書くため（2026-12-07）。
    個人のリポジトリ（`github.com/QwerTayu/...`）へのふつうの push（どのブランチでも。force・タグ・削除・`--all` などは除く）は、送るコミットを調べ、何も見つからなければ聞かずに許可する（`judge_personal_push`。2026-12-11）。調べるのは、作者の名前とメールアドレス・メッセージ・ファイル名・足した行（消した行と前後の行は見ない）。秘密の値（`SECRETS`）はいつも、漏らしたくない言葉（`~/dotfiles-private/claude/push-scan.txt`。言葉のリスト自体が個人情報なので非公開の側に置く）と画像などのバイナリは、公開のリポジトリ（`gh api` で非公開と分からないものを含む）のときだけ見る。見つかったら、何に当たったかだけを書いて聞く（当たった文字そのものは出さない）。同じコマンドでコミットを作る形は、作る前の今は中身を調べられないので聞く。Organization のリポジトリへの push は、どのブランチでも聞く。許す形でも、次のときは聞く。送るブランチの `.github/workflows` に、push で動き、デプロイの言葉（`deploy`・`pages`・`publish`・`wrangler`・`vercel` など）があり、ブランチの指定が送り先に当たるワークフローがあるとき（テストだけの CI と、タグでだけ動くものは聞かない）。`~/dotfiles-private/claude/push-ask.txt` に書いたリポジトリ（GitHub の外でデプロイするもの）。fork のブランチから親に開いている PR があるか、分からないとき（push で相手に通知が飛ぶ）。持ち主が QwerTayu でない（Organization に移した）とき。
    送り先が全部、一時の場所（rm と同じ）の中のリポジトリなら聞かない。打つ場所ではなく送り先で見る（`/tmp` に clone したリポジトリからでも、GitHub に送るなら聞く）。`cd` が失敗すると別のリポジトリから送る形や、同じコマンドの中で送り先の設定を変える形は聞く。
  - `gh pr`・`gh issue` の create・merge・comment・review・close：題、送り先、マージの仕方（`--delete-branch`・`--admin`・`--auto` も）、承認か修正の依頼か、本文の頭。`gh pr ready` はレビューを頼める状態にするか、下書きに戻すかを出す。本文を heredoc で渡したときは読み取らず、そう書く。
  - `gh api` での、PR と issue への書き込み（`pulls`・`issues` の下への GET 以外）と、graphql の mutation：どの PR に何をするか（返信・レビュー・編集・マージなど）、本文の頭。`--input` のファイルがあれば、中を読んで、承認か・行へのコメントの数も出す。リポジトリの設定など、ほかの書き込みは聞かない。
  - Slack の送信・予約送信、Gmail の送信・返信・転送、Calendar の予定の作成・変更・削除・出欠：渡された引数を全部出す（宛先・題・時刻などを先に）。引数名はツールごとに違うので、決め打ちしない。settings.json の PreToolUse の matcher と、guard.py の `SEND_TOOLS` をそろえる。
- 2026-12-04 に、この 1 週間の Bash（約 7,000 回）に当てて確かめた。止まるのは description のない 47 回と、10 月の事故と同じ形の heredoc 1 回。rm で聞くのは約 100 回（前は rm を全部聞いていた）。
- 同じ日に、シェルの構文を読む形に変えて、過去 2 週間の Bash（約 11,000 回）で前の版と比べた。判定が変わったのは 34 回で、`for` の中の push などを新しく聞き、`grep` の検索文字などは聞かなくなった。読み取れなかったのは 1 回。
