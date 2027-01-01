# dotfiles

自分のMac環境の設定ファイル。シェルは bash（Homebrew版）。

## 構成

```
dotfiles/
├── bash/
│   ├── bash_profile        → ~/.bash_profile
│   └── bashrc              → ~/.bashrc
├── git/
│   ├── gitconfig           → ~/.gitconfig
│   └── ignore              → ~/.config/git/ignore
├── homebrew/
│   ├── Brewfile            アプリ・コマンド・VS Code拡張機能の一覧
│   └── brew-check.sh       → ~/.local/bin/brew-check（更新があれば通知する。launchd が毎日実行）
├── mise/
│   └── config.toml         → ~/.config/mise/config.toml（node・java・marp-cli の版）
├── cctag/
│   ├── cctag-update.sh     → ~/.local/bin/cctag-update（cctag の main から Spoke を作り直して入れ替える。launchd が毎日実行）
│   └── test-cctag-update.sh cctag-update.sh を偽のコマンドで動かすテスト
├── chrome/
│   ├── chrome-window-names.py → ~/.local/bin/chrome-window-names（Chrome のウィンドウに profile 名を付ける。launchd が 30 秒ごとに実行）
│   ├── kill-stale-headless.py → ~/.local/bin/kill-stale-headless-chrome（親を失って残った Chrome を止める）
│   └── kill_stale_headless_test.py  プロセス一覧とシグナル送信を差し替えるテスト
├── gws/
│   ├── readme.md           Google Cloud の準備と、アカウントの足し方
│   └── gws.sh              → ~/.local/bin/gws（mise exec を通して gws を呼び、ディレクトリの mise.local.toml で Google アカウントを分ける）
├── launchd/
│   ├── com.qwertayu.brew-check.plist          ~/Library/LaunchAgents/ にコピーして登録する（setup.sh）
│   ├── com.qwertayu.chrome-window-names.plist 同上
│   ├── com.qwertayu.kill-stale-headless-chrome.plist 同上（30 分ごとに残った Chrome を止める）
│   ├── com.qwertayu.cctag-spoke.plist         同上（ログインしたときに cctag の Spoke を裏で起動する）
│   ├── com.qwertayu.cctag-spoke-nutmeg.plist  同上（NUTMEG の Hub につなぐ 2 つ目の Spoke）
│   ├── com.qwertayu.cctag-update.plist        同上（毎日 4:00 に cctag の main から Spoke を作り直す）
│   ├── com.qwertayu.cc-calendar.plist         同上（ログインしたときに cc-calendar を裏で起動する）
│   └── com.qwertayu.close-stale-claude.plist  同上（毎日 5:00 に close-stale-claude を動かす）
├── vscode/
│   ├── settings.json       → ~/Library/Application Support/Code/User/settings.json
│   ├── keybindings.json    → ~/Library/Application Support/Code/User/keybindings.json
│   └── snippets/           → ~/Library/Application Support/Code/User/snippets/
├── claude/
│   ├── readme.md           フォルダごとに Claude Code のアカウント（個人・TMLlab）を分ける仕組みと、TMLlab のアカウントへの入り方
│   ├── claude.sh           → ~/.local/bin/claude（フォルダの mise.local.toml の CLAUDE_ACCOUNT を見て、個人は ~/.claude、TMLlab は ~/.claude-tmllab で claude を起動する）
│   ├── settings.json       → ~/.claude/settings.json
│   ├── CLAUDE.md           → ~/.claude/CLAUDE.md
│   ├── close-stale-sessions.py → ~/.local/bin/close-stale-claude（Herdr のペインで開いたまま 7 日より長く使っていない claude を、Mac が 30 分以上触られていないときに、入力欄に /exit を打って閉じる。状態の分からない claude は閉じずにログに出す。既定は候補を出すだけで、--apply で閉じる。launchd が毎日実行）
│   ├── close_stale_sessions_test.py  close-stale-sessions.py を偽の hc（testdata/fakehc）に向けて動かすテスト
│   ├── statusline.sh       → ~/.claude/statusline.sh（入力欄の下にモデル・effort・組織・利用上限の使用率を出す。コンテキストの窓の大きさを handoff.py のために書き残す）
│   ├── hooks/
│   │   ├── guard.py        PreToolUse フック。CLAUDE.md・mistakes.md の決まりのうち、コマンドの形で見分けられるものを打つ前に止める（guard_test.py がテスト）
│   │   ├── asklog.py       確認の画面（ask）と止めた操作（deny）を ~/.local/state/claude-asks/asks.jsonl に記録する（guard.py と PermissionRequest・PermissionDenied フックから。asklog_test.py がテスト）
│   │   ├── verify.py       Stop フック。書き換えたあと確かめずに完了と言ったら 1 回差し戻す（verify_test.py がテスト）
│   │   ├── handoff.py      Stop・SessionStart フック。コンテキストが 70%（CLAUDE_HANDOFF_PCT）を超えたら（窓は、settings.json の env で 40 万に固定した自動 compact の点 CLAUDE_CODE_AUTO_COMPACT_WINDOW と、モデルの窓の小さい方。放置したときの compact は、env の CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS で 34 万より上に回す） 1 回差し戻し、引き継ぎ資料を ~/.local/state/claude-handoff/ に書かせて /clear を勧めさせる。/clear はユーザーが打つ。/clear のあと、その資料を読み込ませる（handoff_test.py がテスト）
│   │   └── worklog-check.sh  Stop フック。記録していない作業があれば工数の記録を促す（判断は task-management-data の worklog.py check）
│   └── skills.txt          gh skill install で入れる他人の skill の一覧（非公開のリポジトリのものは ~/dotfiles-private/claude/skills.txt）
├── antigravity/
│   └── rules/              → ~/.gemini/config/rules/（Antigravity CLI の agy に、Claude Code と同じ決まりを読ませる入口。中身は frontmatter と、本体を読み込む @[...](path)。00-common と 40-records には agy 向けの読み替えを足し、50-worklog は本文を直接書く。Slack・pstack の決まりは読ませない。skill の一覧 `~/.gemini/config/skills.json` は dotfiles-private に置く）
├── codex/
│   └── AGENTS.md           → ~/.codex/AGENTS.md（Codex CLI に、Claude Code と同じ決まりを読ませる入口。読み込みの書き方がないので、最初に読むファイルを並べ、Codex 向けの読み替えを書く。config.toml は dotfiles-private に置く）
├── herdr/
│   └── readme.md           Herdr アプリの space とタブの分け方（TUI のころの設定はブランチ herdr-tui に残してある）
├── herdr-app/
│   ├── settings.json       → ~/.config/herdr-app/settings.json（テーマ・フォント（UDEV Gothic NF）・利用状況の送信を切る）
│   ├── themes/
│   │   └── dark-modern.json → ~/.config/herdr-app/themes/dark-modern.json（VS Code の Dark Modern の色）
│   ├── AGENTS.local.md     → ~/.config/herdr-app/AGENTS.local.md（この Mac の設定の決まりを agent に伝える）
│   ├── mods/spaces-qt/     → ~/.config/herdr-app/mods/spaces-qt/（同梱の spaces を複製し、アバターの色と文字を名前で決める）
│   ├── mods/md-preview/    → ~/.config/herdr-app/mods/md-preview/（Markdown を整形して出す。Marp は 1 枚ずつめくる・縦に並べるを切り替え）
│   ├── mdview.sh           → ~/.local/bin/mdview（Markdown Preview を今のペインの右に開く）
│   ├── mods/open-choice/   → ~/.config/herdr-app/mods/open-choice/（ローカルのパスを Cmd+クリックで、開き方を選ぶ。画像と PDF は Herdr のビュワーも選べる）
│   ├── mods/image-view/    → ~/.config/herdr-app/mods/image-view/（画像を見る。拡大・縮小と、同じフォルダの前後の画像へのめくり）
│   ├── mods/pdf-view/      → ~/.config/herdr-app/mods/pdf-view/（PDF を 1 ページずつ PNG にして見る。縦に並べる・1 ページずつを切り替え）
│   ├── imgview.sh          → ~/.local/bin/imgview（Image View を今のペインの右に開く）
│   ├── pdfview.sh          → ~/.local/bin/pdfview（PDF View を今のペインの右に開く）
│   ├── mods/git-graph/     → ~/.config/herdr-app/mods/git-graph/（コミットの履歴を枝の線つきで出す。コマンドパレットの「Git Graph」）
│   ├── mods/files-qt/      → ~/.config/herdr-app/mods/files-qt/（同梱の files を複製し、VS Code の Material Icon Theme のアイコンを付ける。アイコンは install-icons.sh が落とす）
│   ├── mods/tabs-qt/       → ~/.config/herdr-app/mods/tabs-qt/（同梱の tabs を複製し、右上に Git Graph のパネルのボタン「Graph」を足す）
│   ├── layouts/qt.json     → ~/.config/herdr-app/layouts/qt.json（同梱の main を複製し、サイドバーを spaces-qt、タブバーを tabs-qt にして、右のパネルに Git Graph を足したもの）
│   ├── upstream.json       複製した元（spaces・main）の版。アプリの installed.json のハッシュを控えたもの
│   └── check-upstream.sh   複製した元がアプリの更新で変わったら通知する（brew-check が毎日呼ぶ）
├── ghostty/
│   └── config.ghostty      → ~/.config/ghostty/config.ghostty
├── karabiner/              → ~/.config/karabiner（フォルダごとリンク）
│   └── karabiner.json      Karabiner-Elements の設定（⌘ 単押しで英数・かな）
├── macos/
│   └── macos.sh            Finder・Dock・トラックパッドなどのmacOS設定
├── setup.sh                シンボリックリンクを貼るスクリプト
├── setup-agent-skills.sh   Claude Code の skill を ~/.claude/skills/ に入れる（setup.sh から呼ばれる）
└── README.md
```

ツールごとにフォルダを分け、リポジトリ内のファイル名はドットなしにしている
（将来 Nix / home-manager / nix-darwin に移行しやすくするため）。

## 新しいMacでのセットアップ

### 1. 開発ツールと Homebrew

```sh
xcode-select --install
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
eval "$(/opt/homebrew/bin/brew shellenv)"
softwareupdate --install-rosetta --agree-to-license
```

Rosetta は OrbStack で Intel（amd64）向けの Docker イメージを動かすのに使う。
入れておかなくても、必要になったときにダイアログで聞かれる。

### 2. clone してアプリを一括インストール

```sh
git clone https://github.com/あなたのユーザー名/dotfiles.git ~/dotfiles
cd ~/dotfiles
brew bundle --file=homebrew/Brewfile
```

bash・bash-completion・gh・VS Code・Chrome・Claude Code・VS Code拡張機能などがまとめて入る。
公式サイトから入れたアプリと重複してエラーになる場合は
`brew install --cask --adopt アプリ名` で Homebrew 管理に移す。

clone 先は `~/dotfiles` でなくてもよい。`setup.sh` は自分が置かれた場所を基準にリンクを貼る。
ただし `setup.sh` を実行した後にフォルダを移動・名前変更・削除すると、リンクが全部切れる。
移動したときは、新しい場所で `./setup.sh` を実行し直す。

### 3. シンボリックリンクを貼る

```sh
./setup.sh
```

既存のファイルがある場合は `.backup` を付けて退避される。
中身を確認して、必要な設定があれば dotfiles 側に移す。

非公開の `QwerTayu/dotfiles-private` を先に `~/dotfiles-private` に clone しておくと、
`setup.sh` が最後に `~/dotfiles-private/setup.sh` も実行して、そちらのリンクも張る（なければ何もしない）。
`agy`（Antigravity CLI）の決まりは、`~/dotfiles-private` と `~/Documents/task-management-data` のファイルを読み込むので、両方を clone してから効く。

続けて、`mise/config.toml` に書いた node・java・marp-cli を入れる。

```sh
mise install
```

### 4. ログインシェルを Homebrew 版 bash にする

```sh
echo /opt/homebrew/bin/bash | sudo tee -a /etc/shells
chsh -s /opt/homebrew/bin/bash
```

ターミナルを開き直して `echo $BASH_VERSION` が 5.x ならOK。
`git ` と打って Tab を押し、サブコマンドが補完されれば bash-completion も有効。

### 5. git の個人情報を設定（このリポジトリには入れない）

名前とメールアドレスは `~/.gitconfig.local` に置き、`git/gitconfig` から `[include]` で読み込む。
`~/.gitconfig.local` は非公開の `QwerTayu/dotfiles-private`（`git/gitconfig.local`）で管理していて、
`~/dotfiles-private` を clone してあれば手順 3 の `setup.sh` がリンクを張る。

dotfiles-private を使わない Mac では、手で作る。

```sh
cat > ~/.gitconfig.local << 'EOF'
[user]
    name = 名前
    email = メールアドレス
EOF
```

### 6. GitHub にログイン

```sh
gh auth login
```

GitHub.com → HTTPS → Yes → Login with a web browser の順に選ぶ。

### 7. Claude Code にログイン

`claude` は、起動したフォルダでアカウントを選ぶラッパー（`claude/claude.sh`）を通る。何も書いていないフォルダでは個人になるので、
まず `~` で個人のアカウントに入る。仕組みと TMLlab への入り方は [`claude/readme.md`](claude/readme.md)。

```sh
cd ~ && claude
```

ブラウザが開くので Claude アカウント（有料プラン）でログインする。
ユーザー全体で使う MCP サーバーがあれば、このフォルダで `claude mcp add --scope user ...` で追加する（TMLlab の側には、起動のたびに写る）。

#### Slack の MCP をワークスペースごとに追加する

Slack 公式の MCP（`https://mcp.slack.com/mcp`）を、ワークスペースごとに別の名前で追加する。
名前ごとに認証するので、切り替えなしで、どのワークスペースも同時に使える。
登録は `~/.claude.json` に、トークンはキーチェーンに入るので、このリポジトリには何も入らない（個人のフォルダで追加する。上の 7 を参照）。
本物のワークスペース名はここに書かない（このリポジトリは public のため）。下の `sample-space` は例。

1. ワークスペースごとに、`slack-<短い名前>` で追加する。`clientId` は Slack 公式の Claude Code 用プラグイン（`slackapi/slack-skills-plugin`）と同じ値。

   ```sh
   claude mcp add-json --scope user slack-sample-space \
     '{"type":"http","url":"https://mcp.slack.com/mcp","oauth":{"clientId":"1601185624273.8899143856786","callbackPort":3118}}'
   ```

2. claude を起動して `/mcp` を開き、追加した名前を 1 つずつ選んで認証する。
   Slack の許可の画面の右上で、名前に合ったワークスペース（例: `sample-space.slack.com`）を選んでから「許可する」を押す。
   「承認をリクエスト」と出たら、そのワークスペースではアプリが承認制なので、管理者に承認してもらう。
3. `claude mcp list` で、全部が `✔ Connected` になっていることを確かめる。
   それぞれに「最近のメッセージを 1 つ見せて」などと頼み、別々のワークスペースの中身が返ることも確かめる。

### 8. macOS の設定

```sh
./macos/macos.sh
defaultbrowser chrome
```

デフォルトブラウザは macOS の仕様で確認ダイアログが出るので、ボタンを押して許可する。

Mac の名前は Mac ごとに違うので `macos.sh` には入れず、手で設定する（例: `QwerTayuMac`）。

```sh
sudo scutil --set ComputerName  名前   # AirDrop・Finder の共有などに表示される名前
sudo scutil --set LocalHostName 名前   # ネットワーク上の名前（名前.local）
sudo scutil --set HostName      名前   # ターミナルのプロンプトの \h
```

システム設定 → 一般 → 情報 → 名前 で変えると、HostName は未設定のまま残るので、HostName だけはコマンドで設定する。

### 9. 手動で許可・確認するもの

スクリプト化できない（macOS のセキュリティ上、手動操作が必要な）もの。

- **Raycast**：非公開のリポジトリ `QwerTayu/dotfiles-private` を `~/dotfiles-private` に clone し、
  Raycast を起動して「Import Settings & Data」で `~/dotfiles-private/raycast/raycast.rayconfig` を読み込む。
  パスワードは 1Password の「Raycast Export」に保存してある。
  ウィンドウ管理を使うので、システム設定 → プライバシーとセキュリティ → アクセシビリティ で Raycast を許可する。
- **SwiftBar**：`setup.sh` がプラグインのフォルダを `~/.config/swiftbar` に設定する。起動して、設定の「Launch at login」をオンにする。
  localhost のポート一覧のプラグインは別のリポジトリ（`QwerTayu/swiftbar-ports`）。`~/Documents/personal/swiftbar-ports` に clone しておくと、
  `setup.sh` がその `install.sh` を実行してリンクを張る。
- **Logi Options+**：初回起動時にアクセシビリティ・入力監視を許可する。
  マウスの「ポイント＆スクロール」でスクロールの向きを「標準」にする（macOS 側はナチュラルなスクロールがオンなので、マウスだけ逆にする）。
- **Chrome のウィンドウ名**：`setup.sh` のあと、launchd の `chrome-window-names` が Chrome を操作する許可を求めてくるので「許可」する。
  各ウィンドウに「【profile 名(タブ数)】タブ名」の名前が付き、Raycast の Switch Windows で profile を見分けられる（タブ名は 30 秒ごとに付け直す）。
  自分で「ウィンドウに名前を付ける」をした名前は残り、前に【profile 名(タブ数)】だけが付く。
  止めるときは `launchctl bootout gui/$(id -u)/com.qwertayu.chrome-window-names`。
- **Karabiner-Elements**：初回起動時に、ドライバ（システム拡張）と入力監視を許可する。
  設定は `setup.sh` がリンクする `karabiner/karabiner.json` にあり、左 ⌘ の単押しで英数、右 ⌘ の単押しでかなになる（ほかのキーと一緒に押せば普通の ⌘）。
  効かないときは、Karabiner の Devices でキーボードの「Modify events」がオンかを確かめる。
- **入力ソース**：システム設定 → キーボード → 入力ソース で「ABC」と「日本語 - ローマ字入力」を追加する。
- **FileVault**：システム設定 → プライバシーとセキュリティ → FileVault がオンか確認する。

### 10. VS Code の Settings Sync を調整

Settings Sync を使う場合は、dotfiles と競合しないように同期項目を絞る。
`Cmd+Shift+P` →「Settings Sync: Configure」で以下のチェックを外す。

- Settings / Keyboard Shortcuts / User Snippets / User Tasks（dotfiles で管理）
- Extensions（Brewfile で管理）

## 日常の運用

### 設定ファイルを追加するとき

1. ツール名のフォルダを作り、ドットなしの名前でファイルを置く
2. `setup.sh` に `link フォルダ/ファイル .リンク先` の行を追加
3. `./setup.sh` を実行

### アプリや VS Code 拡張機能を追加・削除したとき

```sh
brew bundle dump --file=homebrew/Brewfile --force
```

dump すると、末尾に `npm "corepack"` の行ができるので、毎回消す。
corepack は mise で入れた Node に同梱されているもので、自分で入れたものではない。
`brew bundle dump` は、Node のグローバルにある npm のパッケージも書き出すため、これも拾ってしまう。

### アプリを更新するとき

```sh
brew update && brew upgrade
```

Claude Code も Homebrew 版なのでこれで更新される（`claude update` ではなく brew で更新する）。
node・java・marp-cli は mise で入れているので、`mise upgrade` で更新する（`mise/config.toml` に書いた版の範囲で上がる）。
Python は uv で管理していて、Homebrew の Python は入れない。`python3` は uv の Python（`setup.sh` が `uv python install --default` で `~/.local/bin` に置く）。
Python 製の CLI（yt-dlp など）は `uv tool install` で入れ、Brewfile には `uv "..."` の行として書き出される。
更新は `uv python upgrade` と `uv tool upgrade --all`。
`brew-check` は、何かの依存で Homebrew の Python が入っていると通知する。
herdr-core（`hc`）は Homebrew にないので、`setup.sh` が公式のインストーラ（`curl -fsSL https://releases.herdr.dev/core/install.sh | sh`）で `~/.local/bin` に入れる。brew では更新されないので、同じインストーラをもう一度実行して上げる（動いているターミナルは残る）。Herdr アプリ（cask `herdr-app`）は自分で更新し、古くて使えない core があれば入れ直しを手伝う。
Chrome は自動アップデートされるので brew では更新されない。

更新があるかは、毎日 10:00 に launchd が `brew-check` を動かして確かめ、古くなったものがあれば macOS の通知で知らせる。
自動で `brew upgrade` はしないので、通知が来たら上のコマンドで更新する。
ログは `~/Library/Logs/brew-check.log`。すぐ確かめたいときは `brew-check` を直接実行するか、
`launchctl kickstart gui/$(id -u)/com.qwertayu.brew-check` で launchd から動かす。
Chrome や VS Code のように自分で更新するアプリも通知に出る。これはアプリを再起動すると新しい版になる。
launchd は起動したときのタイムゾーンで時刻を数える。新しい Mac でタイムゾーンを JST に変えたあとは再起動しないと、
初期設定の太平洋時間の 10:00（JST の 2:00 ごろ）に動いてしまう。ログの時刻がずれていたら再起動する。

Claude Code の skill は別に更新する。

```sh
gh skill update --all     # claude/skills.txt から入れた skill（--dry-run で確認だけ）。更新したものは skillspector scan ~/.claude/skills/<名前> --no-llm で調べ直す
./setup-agent-skills.sh   # Herdr アプリと herdr-core の skill を、今の版で書き出し直す
```

### cctag の Spoke

cctag の Spoke（`~/.local/bin/cctag-spoke`）は、launchd の `com.qwertayu.cctag-spoke` が、ログインしたときに裏で起動する。
落ちたら起動し直す。ターミナルで `cctag-spoke` を打つ必要はない。
Spoke 自体は dotfiles に入れていない。最初は cctag のリリースから `~/.local/bin` に置き、あとは `cctag-update` が毎日 main から作り直して入れ替える（下の「Spoke の自動更新」。最初の実行で、リリース版は main のビルドに置き換わる）。入っていなければ、このジョブは何もしない。

- 設定とトークンは、Spoke が `~/.config/cctag/config.env` から自分で読む。plist には書かない。
- launchd から起動するので、claude の環境変数（`CLAUDE_CONFIG_DIR` など）を受け継がない。
- ログは `~/Library/Logs/cctag-spoke.log`。
- Spoke は Hub ごとに 1 つしか動かせない（`~/.cctag/spoke-<Hub の URL>.lock`）。ジョブが動いている間にターミナルで同じ Hub の `cctag-spoke` を打つと、そちらは起動できない。
- 別の Hub の Spoke は同時に動かせる（ロックもペアリングの `~/.cctag/pairings-<Hub の URL>.json` も Hub ごとに分かれる）。NUTMEG の Hub（`wss://cctag-hub.iodine2.net`）には、`com.qwertayu.cctag-spoke-nutmeg` が `CCTAG_ENV_FILE=~/.config/cctag/nutmeg.env` で 2 つ目の Spoke を起動する。`nutmeg.env` がなければ何もしない。ログは `~/Library/Logs/cctag-spoke-nutmeg.log`、止める・起動し直すコマンドは下のラベルを `com.qwertayu.cctag-spoke-nutmeg` に替える。
- herdr-core は Spoke が起動しない。Herdr アプリを開くまでは、Slack で `@cctag connect` を送っても、herdr-core が動いていないと返る。

```sh
launchctl print gui/$(id -u)/com.qwertayu.cctag-spoke | grep -E 'state|pid'   # 動いているか
launchctl kickstart -k gui/$(id -u)/com.qwertayu.cctag-spoke                 # 起動し直す（Spoke を更新したあとなど）
launchctl bootout gui/$(id -u)/com.qwertayu.cctag-spoke                      # 止める（次にログインするか setup.sh を実行すると、また動く）
```

#### Spoke の自動更新

launchd の `com.qwertayu.cctag-update` が、毎日 4:00 に `cctag-update`（`cctag/cctag-update.sh`）を実行する。

- cctag の main に新しいコミットがあれば、`~/.local/share/cctag-update/cctag` に clone（2 回目からは fetch）し、`bun install`・`npm test`・`bun build --compile src/spoke/index.ts` をして `~/.local/bin/cctag-spoke` を入れ替える。そのあと、動いている Spoke のジョブ（TMLlab・NUTMEG）を起動し直す。
- 始める前に、GitHub に届くまで 5 秒おきに最大 60 秒待つ（スリープから起きた直後は、ネットワークがまだつながっていないことがある）。それでも fetch に失敗したら通知する。
- テストが落ちたら入れ替えない。今のバイナリを `~/.local/share/cctag-update/cctag-spoke.prev` に退避できなければ、入れ替えない。
- 起動し直すのは、プロセスが動いているジョブだけ。新しい版の確かめには、入れ替える前に Hub につながっていた Spoke だけを使う（片方の Hub が落ちているだけで、新しい版を悪いと決めつけないため）。どの Spoke もつながっていなければ、通知せずに入れ替えを見送る。
- 確かめに使う Spoke が 30 秒以内に Hub に登録できなければ、退避したバイナリに戻す。戻しても登録できなければ、別の通知（Hub とネットワークを確かめる）を出す。どれも次の日にもう一度試す。
- 入れたコミットは `~/.local/share/cctag-update/installed` に残る。ログは `~/Library/Logs/cctag-update.log`。
- 手元で直した版を入れている間は、`~/.cctag/update-hold` を置いて止める。止めている間も、main が進んだら 1 コミットにつき 1 回通知する。直しが main に入ったら、このファイルを消す。

```sh
cctag-update                                                  # 今すぐ確かめる（結果はログと通知）
cctag-update --dry-run                                        # clone・テスト・ビルドまでして、入れ替えない（update-hold があっても動く）
tail ~/Library/Logs/cctag-update.log                          # 結果を見る
touch ~/.cctag/update-hold                                    # 自動更新を止める（消すと戻る）
cctag/test-cctag-update.sh                                    # スクリプトを直したら（偽のコマンドで動かす。実機の Spoke には触れない）
```

### cc-calendar

[cc-calendar](https://atinfinity.github.io/cc-calendar/ja/) は、Claude Code のセッションをカレンダーで見せる Web UI。
launchd の `com.qwertayu.cc-calendar` が、ログインしたときに裏で起動し、落ちたら起動し直す。
ブラウザで http://127.0.0.1:18765 を開いて見る。

- 本体は Brewfile の `uv "cc-calendar"` の行で入る（`uv tool install cc-calendar`）。入っていなければ、このジョブは何もしない。
- 読むのは `~/.claude/projects`。`~/.claude-tmllab/projects` はそこへのリンクなので、TMLlab のアカウントのセッションも出る。
- ThorMac から ssh で nida を操作した作業は、ThorMac の claude の記録なので、そのまま出る。
- 127.0.0.1 でしか待ち受けず、ほかのホスト名宛てのリクエストは断る。認証はない。
- ログは `~/Library/Logs/cc-calendar.log`。
- 更新は `uv tool upgrade cc-calendar` のあと、下の「起動し直す」を打つ。

```sh
launchctl print gui/$(id -u)/com.qwertayu.cc-calendar | grep -E 'state|pid'   # 動いているか
launchctl kickstart -k gui/$(id -u)/com.qwertayu.cc-calendar                 # 起動し直す（更新したあとなど）
launchctl bootout gui/$(id -u)/com.qwertayu.cc-calendar                      # 止める（次にログインするか setup.sh を実行すると、また動く）
```

### kill-stale-headless-chrome

画面撮影などのあとに残った Chrome を、launchd が 30 分ごとに `--apply` で止める。
対象は親が launchd（PPID 1）で、起動から 1 時間以上たった Google Chrome、Google Chrome for Testing、Chromium、chrome-headless-shell の本体。
`--user-data-dir` が `/tmp/`、`/private/tmp/`、`/var/folders/`、`/private/var/folders/` の下にあるものに限る。
`--headless` の有無は問わないので、同じ条件で手動起動した Chrome も対象になる。

- 本体に SIGTERM を送り、10 秒待っても残っていれば、本体と、同じプロファイルを使う本体の子の Helper に SIGKILL を送る。プロファイルは消さない。
- 本体に確立済みの TCP 接続がある Chrome は、CDP でつないで使っている最中とみなす。ログに「使用中なので見送り」と出し、止めない。
- 使用中かどうかは、調べたその瞬間の接続だけで決める。コマンドのたびにつないで切る使い方では、つないでいない合間に当たると止まる。
- lsof で接続を確かめられない Chrome（lsof の失敗・時間切れ）も、ログに「接続を確かめられないので見送り」と出し、止めない。
- `--remote-debugging-pipe` で起動した Chrome は、パイプ（fd 3・4）の相手がいるかを lsof で確かめる。相手がいれば使用中とみなし、ログに「パイプで使用中なので見送り」と出し、止めない。
- パイプの相手がいない Chrome（本体が固まり、パイプが閉じても終われなかったものなど）は、パイプでない Chrome と同じく TCP の接続で決める。相手がいないとみなすのは、lsof が fd 3・4 を、名前が空のパイプか、相手が `->(none)` の UNIX ソケットとして出したときと、fd 3・4 がないときだけ。
- fd 3・4 がほかの形（名前付きパイプ、パスに bind した UNIX ソケット、lsof が種類や名前を出さないものなど）のときは、相手がいても見えないことがあるので、「接続を確かめられないので見送り」と出し、止めない。パイプを調べる lsof が失敗・時間切れのときも同じ。
- パイプの相手を持っているのが CDP を使うプロセスでなく、ほかのプロセス（置き去りの親の子が受け継いだものなど）でも、使用中と見分けられないので見送る。
- パイプの相手の有無は、lsof がパイプと UNIX ソケットの相手のアドレス（`->0x…`）を出すことに頼っている。macOS が相手のアドレスを出さなくなると、使用中のパイプの Chrome も相手がいないように見え、TCP の接続がなければ止まる。
- 画面を開いて使っている一時プロファイルの Chrome（`open -na "Google Chrome" --args --user-data-dir=/tmp/...` など）も対象になる。止まったら起こし直す前提で使う。
- ログは `~/Library/Logs/kill-stale-headless-chrome.log`。候補も見送る Chrome もなければ何も書かない。見送る Chrome があると、30 分ごとに見送りの行が書かれる。
- テストは `python3 -I chrome/kill_stale_headless_test.py`。本物の Chrome は起動しない。

```sh
kill-stale-headless-chrome             # 候補だけを見る
kill-stale-headless-chrome --hours 2   # 起動から 2 時間以上の候補を見る
```

### close-stale-claude

Herdr のペインで開いたままの Claude Code の会話のうち、7 日より長く使っていないものを閉じる（`claude/close-stale-sessions.py`）。
launchd の `com.qwertayu.close-stale-claude` が、毎日 5:00 に `--apply` で動かす。スリープしていたら、起きたあとに 1 回動く。

- 閉じるのは、状態が idle か done で、入力欄が空の会話だけ。Mac が 30 分以上触られていなければ閉じ、触られていればその日は候補をログに出すだけにする。
- hc が状態を出していない claude（開き直したあとに状態を知らせていないもの）は閉じず、「状態が分からないので送らない（手で閉じる）」とログに出す。
- 閉じた会話は、ログのセッション ID で `claude --resume <ID>` を打てば開き直せる。
- ログは `~/Library/Logs/close-stale-claude.log`。「手で確かめる」と出た行は、その端末の入力欄に `/exit` が残っていないかを見る。
- テストは `python3 -I claude/close_stale_sessions_test.py`（偽の hc に向けて動かすので、本物の会話には触らない）。

```sh
close-stale-claude                                                          # 閉じる候補を出すだけ（閉じない）
close-stale-claude --days 14                                                # 14 日より長く使っていないものの候補を出す
launchctl kickstart gui/$(id -u)/com.qwertayu.close-stale-claude            # 今すぐ 1 回動かす（--apply で閉じる）
launchctl bootout gui/$(id -u)/com.qwertayu.close-stale-claude              # 止める（setup.sh を実行すると、また動く）
```

### macOS の設定を変えたいとき

`macos/macos.sh` に `defaults write` の行を追加して実行する。

GUI（システム設定）で変えた設定を取り込みたいときは、`~/dotfiles` で Claude Code を起動して
次のように頼むと、変更前後の `defaults read` の差分から `defaults write` に起こしてくれる。

```
これからシステム設定で〇〇を変更します。
変更前と変更後の defaults の差分を取って、macos/macos.sh に追記してください。
```

差分が見つからない設定は `defaults` で再現できないタイプなので、
このREADMEの「手動で許可・確認するもの」に手順として書いておく。

### Raycast の設定を変えたとき

Raycast の設定は、このリポジトリ（public）ではなく非公開の `QwerTayu/dotfiles-private`（`~/dotfiles-private`）に置く。
書き出す項目は選べず、クリップボード履歴なども全部入るため。

Raycast で「Export Settings & Data」を実行し、保存先に `~/dotfiles-private/raycast/` を選ぶ。
パスワードは 1Password の「Raycast Export」と同じものにする。
書き出されたファイル（`Raycast-...rayconfig`）を `raycast.rayconfig` に上書きで名前を変えて、コミットする。

```sh
cd ~/dotfiles-private
mv raycast/Raycast-*.rayconfig raycast/raycast.rayconfig
git add raycast/raycast.rayconfig && git commit -m "update raycast settings" && git push
```

中身は暗号化されているので git で差分は見られない。

### 変更を保存する

```sh
git add .
git commit -m "変更内容"
git push
```

## 管理の分担

| 対象 | 管理方法 |
|---|---|
| シェル・git・VS Code・Claude Code の設定 | dotfiles（シンボリックリンク） |
| アプリ・コマンド・VS Code 拡張機能 | Brewfile |
| node・java などの言語の版 | mise（`mise/config.toml`。プロジェクトごとの版はそのリポジトリの `mise.toml`） |
| Finder・Dock・トラックパッドなどの macOS 設定 | macos/macos.sh |
| アクセシビリティ許可・FileVault・デフォルトブラウザの確認 | 手動（このREADMEに手順を記載） |
| Raycast の設定・拡張機能 | dotfiles-private（非公開。暗号化した `.rayconfig` を Import） |
| Chrome のブックマーク・拡張機能 | Google アカウントの同期 |
| VS Code の UI 状態 | Settings Sync（または管理しない） |
| Claude Code のログイン情報・履歴（`~/.claude.json` など） | 管理しない |
| Claude Code の skill（`~/.claude/skills/`） | 中身は管理しない。`setup-agent-skills.sh` と `claude/skills.txt` で入れ直す |
| Antigravity CLI（agy）から読む skill の一覧（`~/.gemini/config/skills.json`） | dotfiles-private（非公開。外す skill の名前に非公開のものが入るため）。`~/.claude/skills` を読ませる |
| Antigravity CLI（agy）本体の設定（`~/.gemini/antigravity-cli/settings.json`） | 管理しない（設定保存時にファイルを置き換えるためシンボリックリンクが切れる） |
| Codex CLI の設定（`~/.codex/config.toml`） | dotfiles-private（非公開。信頼したフォルダのパスを Codex が書き足すため）。ログイン情報 `~/.codex/auth.json` は管理しない |

## メモ

- Mac のターミナルはログインシェルで起動するので `.bash_profile` が読まれる。
  設定本体は `bashrc` に書き、`bash_profile` から読み込んでいる。
- `setlocale` の警告が出る場合は `bash_profile` の `LANG` / `LC_ALL` を確認。
- `~/.claude/` はフォルダごとリンクせず、自分で書くファイルだけを個別にリンクする
  （フォルダ内には会話履歴なども溜まるため）。
- `~/.claude.json` は Claude Code が自動で書き換える状態ファイルなので dotfiles に入れない。
- `~/.config/herdr-app/` もフォルダごとリンクせず、`settings.json`・`themes/dark-modern.json`・`AGENTS.local.md` だけをリンクする
  （同じフォルダに、アプリが書く状態のファイルや同梱の mod が溜まるため）。アプリの Settings で変えても、リンクは切れずに dotfiles の
  `settings.json` が書き換わる（ズームを変えたときも書き換わるので、差分が出たらコミットするか戻す）。
  `keys.json` はリンクしない（一度でも書き換えると、アプリを更新したときに新しい既定のキーが入らなくなるため）。
  ただし、Cmd+W・Cmd+Shift+W で閉じる前に確かめるため、手元の `keys.json` に次の節を足してある（2026-12-16）。新しい Mac では、
  アプリを一度開いて `keys.json` ができてから、同じ節を手で足す。これで手元の `keys.json` は書き換えたものになったので、アプリを更新して
  新しい既定のキーが出ても自動では入らない。アプリの更新の内容で新しいキーを見かけたら、手で足す。

  ```json
  "layout:qt": { "cmd-w": "tabs-qt.close-tab", "cmd-shift-w": "tabs-qt.close-pane" }
  ```
- Herdr アプリの mod を複製して直したもの: 同梱の `spaces`（サイドバーの space の一覧）を `spaces-qt` に、`tabs`（タブバー）を `tabs-qt` に、layout の `main` を `qt` に複製した。
  `tabs-qt` は、右上の Files・Changes のボタンの右に「Graph」を足し、右のパネルで自作の Git Graph を開けるようにしたもの。
  `files-qt` は同梱の `files`（Files のパネル）の複製で、ファイルとフォルダに VS Code の Material Icon Theme の色付きのアイコンを付ける（cybertron288/herdr-mods の file-icons を参考に、自分で書いた）。
  アイコン（npm の material-icon-theme。MIT）は `install-icons.sh` が版を決めて落とし、sha512 で確かめて `~/.config/herdr-app/mods/files-qt/icons/` に置く。
  `spaces-qt` は、`├─ ` で始まる space（グループの中のリポジトリ）と、それ以外の space（見出し。名前に絵文字を付けない）でアバターを分ける。
  見出しは青の 📂、`├─ ` の space はグレーに名前の頭文字（`├` ではなく）を出す（`main.js` の先頭の `QT_HEADING_COLOR`・`QT_HEADING_AVATAR`・`QT_REPO_COLOR`）。
  `main.js` を書き換えても、リンクなのでアプリは読み直さない。`touch -h ~/.config/herdr-app/mods/spaces-qt/main.js` で読み直させる。
  新しい Mac では、アプリの layout を `qt` に切り替える（コマンドパレットの layout の切り替え、または `herdr-app do layout.switch qt`）。
  複製したものには、アプリを更新しても同梱の版の直しが入らない。`check-upstream.sh` が、アプリの `installed.json` に記録された同梱のファイルの
  ハッシュを `upstream.json` と比べ、変わっていたら通知する。そのときは `~/.config/herdr-app/mods/spaces/main.js`（新しい版）と
  `spaces-qt/main.js` の差を見て取り込み、`upstream.json` を今の `installed.json` の値に書き直す。
- Markdown を整形して見たいときは、別のペインで `glow ファイル.md`。
  Herdr アプリの中では、`mdview ファイル.md` で右のペインに整形して開く（コマンドパレットの「Markdown Preview」でも開ける）。
  ターミナルに出た `.md` のパスを Cmd を押しながらクリックすると、ダイアログで開く（`link.js`。リンクにすると読まれないので `setup.sh` がコピーする）。
  ほかのローカルのパス（`.html`・画像・PDF・フォルダなど）は、Cmd を押しながらクリックすると、既定のアプリで開くか Finder で場所を開くかを選ぶダイアログが出る（mod の `open-choice`）。
  画像と PDF のときは、1 番に「View in Herdr」（Image View・PDF View のダイアログで開く。下の項目）が加わって 3 択になる。Enter か数字のキーで選べる。
  URL は、mac の普通の開き方（既定のブラウザ）で開く。
  Marp のスライド（frontmatter に `marp: true`）は、mise の marp-cli で 1 枚ずつ PNG にして見せる。「Slides」で 1 枚ずつ（←→ でめくる）、
  「Scroll」で縦に並べる。保存すると表示も更新される。PNG は `~/.config/herdr-app/cache/md-preview/` に作り、ペインを閉じると消す（残ったものは 1 日たつと消す）。
  Markdown の中の画像（画像だけの行の `![](...)` と `<img src>`）は、同じ所にコピーして表示する（表示の部品が画像を描かないため）。
  言語を書いたコードブロックは、Shiki（VS Code と同じ文法の定義。`install-shiki.sh` が `~/.local/share/herdr-md-preview/` に入れる）で色を付け、
  右上に「Copy」のボタンを置く。アプリのコードエディタの部品は、最後の行の下に余白を取って中でスクロールしてしまうので使わない。
  色付けは、ファイルを開いたとき・保存したときと、md-preview のペインにフォーカスが移ったときにする。
  GitHub のアラート（`> [!NOTE]` など 5 種）と `<details>` も、表示の部品が対応していないので mod が描く（アラートのアイコンは `icons/` の自作の SVG）。
  ` ```mermaid ` のブロックは `mermaid-png.sh` が PNG にして出す。作ったときは mermaid-cli が mise の trust policy で止まった（依存の chromium-bidi。2027-01-01 には入るようになった）ので使わず、
  mermaid.js（版を決めて npm から 1 度だけ落とし、sha512 で確かめて `~/.local/share/herdr-md-preview/` に置く）を Google Chrome の headless で動かす。
  Marp のスライドの中の Mermaid は、まだ図にならない。
  図をファイルに書き出したいときは、mise の mermaid-cli で `mmdc -i 図.mmd -o 図.png`（`.svg`・`.pdf` も可）。
  Herdr アプリの外では、VS Code の拡張機能（`marp-team.marp-vscode`）か、`marp --preview` で見る。
- 画像と PDF は、Herdr アプリの中で `imgview ファイル`・`pdfview ファイル` で右のペインに開く（コマンドパレットの「Image View」「PDF View」、
  ターミナルのパスを Cmd+クリックして出る `open-choice` の 1 番でも開ける）。
  Image View は、ペインに収めて出し、`+` `-` と Cmd+ホイールで拡大・縮小、`0` で収める、`1` で等倍、←→ で同じフォルダの前後の画像に移る。
  PNG・JPEG・GIF・WebP・SVG はそのまま、HEIC・TIFF・AVIF・BMP・ICO は `sips` で PNG にして出す。
  PDF View は、mupdf-tools（Brewfile）の `mutool draw` で 200 dpi の PNG にして出す（8 ページずつ描き、描けたぶんから出す）。
  「Scroll」で縦に並べ、「Pages」で 1 ページずつ（←→ でめくる）。ファイルが書き換わったら（LaTeX のビルドなど）描き直す。
  画面に出すのは見えているページだけだが、PNG は開いたときと描き直すたびに全ページ作る（見ているページの辺りから描く）。
  文字の PDF なら 300 ページで 8 秒・12MB ほど。画像の多い PDF やスキャンした PDF はページ数に応じて重くなり（1 ページ数 MB）、
  描き直しの間は前の PNG も残すので、容量はその 2 倍になる。
  文字は選べない（画像なので）。文字を選ぶときは「Preview」で既定のアプリで開く。
  どちらも、写した画像は `~/.config/herdr-app/cache/image-view/`・`pdf-view/` に置き、ペインを閉じると消す（描いている途中に閉じたときも消す）。
  mod の読み直しなどで残ったものは 1 日たつと消す。開いているペインのものは 1 時間ごとに touch するので、1 日以上開いていても消えない。
  アプリは 16MiB を超える画像のファイルを描かない（真っ白になる）。Image View は、透過がなければ JPEG にし、透過があれば縦横を縮めて、
  16MiB に収めたものを出す。PDF View は、16MiB を超えたページの PNG を JPEG にし、大きなページ（ポスターなど）は長い辺が 4096px を超えない細かさで描く。
  `herdr-app/tests/` に、mod の `main.js` を node で動かすテストがある（`herdr`・`gpui-kit`・`gpui-base` は `tests/mocks/` に差し替える）。
  `node --import ./herdr-app/tests/register.mjs --test 'herdr-app/tests/*.test.mjs'` で動かす。
- `~/.local/bin` は `bash_profile` で PATH に入れていて、`setup.sh` が dotfiles のスクリプト（`brew-check`、`chrome-window-names`、`gws`、`claude`）をここにリンクする。
- Herdr アプリの space とタブの分け方（space 1 つ = リポジトリ 1 つ）は `herdr/readme.md` にまとめている。
- Herdr アプリの色は VS Code の Dark Modern（`workbench.colorTheme`）に合わせている。
  Herdr アプリは、ターミナルの色（背景・ANSI の16色）を Ghostty と同じ値にし、パネルの色を TUI のころの herdr の `[theme.custom]` と同じ値にしている（`herdr-app/themes/dark-modern.json`）。
  色の値は VS Code 本体の `extensions/theme-defaults/themes/dark_modern.json` から取った。
  Ghostty と Herdr アプリの背景と ANSI の16色も、VS Code の統合ターミナルの値にしている。
- ふだんのターミナルは Herdr アプリ。Herdr の外で使うターミナルとして Ghostty も残している（Terminal.app より速く、kitty graphics protocol の画像も出せる）。
- `~/.claude/skills/` の中身は dotfiles に入れない。`setup-agent-skills.sh` が出どころごとに入れる。
  - Herdr アプリと herdr-core の skill: `herdr-app --skill` と `hc --skill` の出力を、`~/.claude/skills/herdr-app/SKILL.md` と
    `~/.claude/skills/herdr-core/SKILL.md` に書き出す。出力に skill の名前と説明（frontmatter）がないので、`setup-agent-skills.sh` が先頭に足す。
  - 他人の skill: `claude/skills.txt` の各行を `gh skill install ... --dir <一時フォルダ>` で入れ、
    [SkillSpector](https://github.com/NVIDIA/SkillSpector)（`skillspector scan --no-llm`）で調べてから `~/.claude/skills/` に移す。
    リポジトリは clone されず、その skill のフォルダだけがコピーされる。
    `--dir` で入れたものは、`--agent claude-code --scope user` で入れたものと中身が同じ（`gh skill update` が読む frontmatter の metadata も同じ）。
    点数が 50 を超えたら（`skillspector` の終了コード 1）・調べられなかったら入れない。
    指摘を読んで入れてよいと決めたら、`SKILL_SCAN_ALLOW="<名前>" ./setup-agent-skills.sh` で入れる。
    `skillspector` がなければ入れずに飛ばす（新しい Mac では `brew bundle` のあとに実行し直す）。
    Claude が `claude plugin install`・`gh skill install`・`npx skills add` で直接入れようとしたら（`git clone`・`cp` などで `~/.claude/skills` に置く形、`gh skill update`、`claude plugin update` も）、`claude/hooks/guard.py` が止めるか聞く。
    非公開のリポジトリ（研究室の Organization など）の skill は、名前を公開しないよう `~/dotfiles-private/claude/skills.txt` に同じ形で書く。`setup-agent-skills.sh` は、あれば続けて読む。
    `gh skill` には lockfile も削除コマンドもない。消すときは `claude/skills.txt` の行と `~/.claude/skills/<名前>` を手で消す。
    `gh skill` はまだ preview なので、使い方が変わることがある。
  - 自作の skill: [QwerTayu/personal-agent-skills](https://github.com/QwerTayu/personal-agent-skills)（public）に置く。
    `setup-agent-skills.sh` は次の 2 つを行う。
    1. `~/Documents/personal/personal-agent-skills` がまだなければ clone する（新しい Mac 用）。
    2. リポジトリの `skills/` の中で `SKILL.md` があるフォルダごとに、`~/.claude/skills/` へリンクを張る
       （例: `~/.claude/skills/foo` → `~/Documents/personal/personal-agent-skills/skills/foo`）。
       `SKILL.md` がないフォルダは飛ばす。
    リンクなので、リポジトリで編集すればすぐ反映される（`gh skill` のコピーではなくリンクにしている理由）。
    skill を足したら `./setup-agent-skills.sh` を実行し直す。
  - 非公開の自作 skill: `~/Documents/personal/personal-agent-skills-private` に置く。`setup-agent-skills.sh` は扱わないので、
    そのリポジトリの `CLAUDE.md` のとおり、`ln -s` で `~/.claude/skills/` へ手でリンクを張る。
    `guard.py` の `check_copy_skill` は、この 2 つのリポジトリの skill へのリンクは聞かない。2 つのリポジトリに置くもの自体も見ないので、他人の skill をここに写さない。
- 認証情報（SSH鍵、トークンなど）はコミットしない。
- Raycast の 1Password 拡張は入れない（Raycast と 1Password CLI を連携しない）。
  CLI 連携は一度許可すると、しばらく Raycast のプロセスから `op` で vault を読めるため、
  Raycast 本体や他の拡張機能に問題があったときに 1Password の中身が漏れるおそれがある。
  代わりに 1Password 標準のクイックアクセス（`Cmd + Shift + Space`）を使う。
- 最終目標はこの[dotfiles](https://github.com/YosukeIida/dotfiles)

## やめたもの

使わなくなったものは消して、ここに 1 行ずつ書く。戻すときは、書いてあるコミットから取り出す（例: `git checkout 55c600b -- fresh lazygit`）。

- herdr の TUI（2026-11-26 に Herdr アプリへ乗り換え）: ブランチ `herdr-tui`（`03bf25e`）
- terminal-browser と marp-preview（Herdr アプリの md-preview と、既定のブラウザで開く形に置き換え）: `637e327`
- fresh（エディタ）、lazygit、delta（lazygit の差分の表示に使っていた）（2026-11-27。コミットの履歴は git-graph、変更の確かめは Herdr アプリの Changes パネルで見る）: `55c600b`
