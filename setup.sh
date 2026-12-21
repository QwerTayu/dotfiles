#!/bin/bash
set -eu
DOTFILES="$(cd "$(dirname "$0")" && pwd)"

link() {
  local src="$DOTFILES/$1" dst="$HOME/$2"
  mkdir -p "$(dirname "$dst")"
  # 既存の普通のファイルがあればバックアップしてlogに出力
  if [ -e "$dst" ] && [ ! -L "$dst" ]; then
    mv "$dst" "$dst.backup"
    echo "backup: $dst -> $dst.backup"
  fi
  ln -sfn "$src" "$dst"
  echo "link: $dst -> $src"
}

# ここにリンクを追加していく
link bash/bash_profile               .bash_profile
link bash/bashrc                     .bashrc
link git/gitconfig                   .gitconfig
link git/ignore                      .config/git/ignore
link vscode/settings.json            "Library/Application Support/Code/User/settings.json"
link vscode/keybindings.json         "Library/Application Support/Code/User/keybindings.json"
link vscode/snippets                 "Library/Application Support/Code/User/snippets"
link claude/settings.json            .claude/settings.json
link claude/CLAUDE.md                .claude/CLAUDE.md
link claude/statusline.sh            .claude/statusline.sh
# Antigravity CLI（agy）に、Claude Code と同じ決まりを読ませる入口（本体は CLAUDE.md・dotfiles-private・task-management-data のファイル）
link antigravity/rules/00-common.md          .gemini/config/rules/00-common.md
link antigravity/rules/10-environment.md     .gemini/config/rules/10-environment.md
link antigravity/rules/20-preferences.md     .gemini/config/rules/20-preferences.md
link antigravity/rules/30-mistakes.md        .gemini/config/rules/30-mistakes.md
link antigravity/rules/40-records.md         .gemini/config/rules/40-records.md
link antigravity/rules/50-worklog.md         .gemini/config/rules/50-worklog.md
# Codex CLI に、Claude Code と同じ決まりを読ませる入口（config.toml は dotfiles-private に置く）
link codex/AGENTS.md                 .codex/AGENTS.md
# Herdr アプリは、自分で書くファイルだけをリンクする（同じフォルダに状態のファイルが溜まるため）
link herdr-app/settings.json         .config/herdr-app/settings.json
link herdr-app/themes/dark-modern.json .config/herdr-app/themes/dark-modern.json
link herdr-app/AGENTS.local.md       .config/herdr-app/AGENTS.local.md
# 同梱の spaces を複製して直した mod と、それを使う layout（アプリが書く jsconfig.json などが混ざらないよう、ファイルごとにリンクする）
link herdr-app/mods/spaces-qt/main.js  .config/herdr-app/mods/spaces-qt/main.js
link herdr-app/mods/spaces-qt/mod.json .config/herdr-app/mods/spaces-qt/mod.json
link herdr-app/mods/tabs-qt/main.js    .config/herdr-app/mods/tabs-qt/main.js    # 同梱の tabs の複製（右上に Graph のボタンを足す）
link herdr-app/mods/tabs-qt/mod.json   .config/herdr-app/mods/tabs-qt/mod.json
link herdr-app/mods/files-qt/main.js   .config/herdr-app/mods/files-qt/main.js   # 同梱の files の複製（Material Icon Theme のアイコンを付ける）
link herdr-app/mods/files-qt/mod.json  .config/herdr-app/mods/files-qt/mod.json
link herdr-app/layouts/qt.json       .config/herdr-app/layouts/qt.json
# 自作の mod: Git Graph（コマンドパレットの「Git Graph」でタブとして開く）
link herdr-app/mods/git-graph/main.js  .config/herdr-app/mods/git-graph/main.js
link herdr-app/mods/git-graph/mod.json .config/herdr-app/mods/git-graph/mod.json
link herdr-app/mods/git-graph/icons    .config/herdr-app/mods/git-graph/icons    # ブランチの印のアイコン（svg だけなので、フォルダごとリンクする）
# 自作の mod: Markdown Preview（Marp のスライドも。コマンドパレットの「Markdown Preview」、またはターミナルで mdview）
link herdr-app/mods/md-preview/main.js  .config/herdr-app/mods/md-preview/main.js
link herdr-app/mods/md-preview/mod.json .config/herdr-app/mods/md-preview/mod.json
link herdr-app/mods/md-preview/icons   .config/herdr-app/mods/md-preview/icons   # アラートのアイコン（svg だけなので、フォルダごとリンクする）
link herdr-app/mods/md-preview/mermaid-png.sh .config/herdr-app/mods/md-preview/mermaid-png.sh
link herdr-app/mods/md-preview/highlight.mjs  .config/herdr-app/mods/md-preview/highlight.mjs
# link.js（.md のパスを Cmd+クリックで開く）は、リンクにするとアプリが「mod のフォルダの外」として読まないので、コピーする。書き換えたら setup.sh を実行し直す
mkdir -p "$HOME/.config/herdr-app/mods/md-preview" && cp "$DOTFILES/herdr-app/mods/md-preview/link.js" "$HOME/.config/herdr-app/mods/md-preview/link.js" && echo "copy: md-preview/link.js"
# 自作の mod: open-choice（ローカルのパスを Cmd+クリックしたとき、既定のアプリで開くか Finder で場所を開くかを選ぶ。画像と PDF は、1 番に Herdr のビュワーで見るのが加わる）。link.js は同じ理由でコピー
link herdr-app/mods/open-choice/main.js  .config/herdr-app/mods/open-choice/main.js
link herdr-app/mods/open-choice/mod.json .config/herdr-app/mods/open-choice/mod.json
cp "$DOTFILES/herdr-app/mods/open-choice/link.js" "$HOME/.config/herdr-app/mods/open-choice/link.js" && echo "copy: open-choice/link.js"
link herdr-app/mdview.sh             .local/bin/mdview
# 自作の mod: Image View・PDF View（画像と PDF を見る。PDF は mupdf-tools の mutool で 1 ページずつ PNG にする）。Cmd+クリックでは open-choice の 1 番から開く
for m in image-view pdf-view; do
  link herdr-app/mods/$m/main.js  .config/herdr-app/mods/$m/main.js
  link herdr-app/mods/$m/mod.json .config/herdr-app/mods/$m/mod.json
done
link herdr-app/imgview.sh            .local/bin/imgview
link herdr-app/pdfview.sh            .local/bin/pdfview
link mise/config.toml                .config/mise/config.toml
link ghostty/config.ghostty          .config/ghostty/config.ghostty
link karabiner                       .config/karabiner   # フォルダごとリンクする（Karabiner はファイルを置き換えて保存するので、ファイルのリンクは切れる）
link homebrew/brew-check.sh          .local/bin/brew-check
link cctag/cctag-update.sh           .local/bin/cctag-update
link chrome/chrome-window-names.py   .local/bin/chrome-window-names
link chrome/kill-stale-headless.py .local/bin/kill-stale-headless-chrome   # 親を失った一時プロファイルの Chrome を止める
link gws/gws.sh                      .local/bin/gws
link claude/close-stale-sessions.py .local/bin/close-stale-claude   # 1 週間使っていない Herdr の claude を /exit で閉じる（launchd が毎日 5:00）
link claude/claude.sh                .local/bin/claude   # フォルダの mise.local.toml で Claude Code のアカウントを分ける（claude/readme.md）

# 1Password CLI の補完を書き出す（bashrc で毎回 op を動かさないため。op を更新したら setup.sh を実行し直す）
if command -v op >/dev/null; then
  mkdir -p "$HOME/.local/share/bash-completion/completions"
  op completion bash > "$HOME/.local/share/bash-completion/completions/op"
  echo "completion: ~/.local/share/bash-completion/completions/op"
fi

# launchctl bootout は、ジョブを外し終わる前に返ることがある。外し終わる前に bootstrap すると「Bootstrap failed: 5」で
# 失敗し、set -e で setup.sh がそこで止まる（ジョブは外れたまま）。外し終わるのを 5 秒まで待ってから登録し、
# それでも失敗したら 1 秒おいて 1 回やり直す。やり直しても失敗したら知らせて、setup.sh は続ける
load_agent() {
  local label="$1" plist="$2" target="gui/$(id -u)" i
  launchctl bootout "$target/$label" 2>/dev/null || true
  for i in $(seq 1 50); do
    launchctl print "$target/$label" >/dev/null 2>&1 || break
    sleep 0.1
  done
  if ! launchctl bootstrap "$target" "$plist" 2>/dev/null; then
    sleep 1
    if ! launchctl bootstrap "$target" "$plist"; then
      echo "launchd: $label の登録に失敗（あとで launchctl bootstrap $target $plist を手で打つ）" >&2
      return 0
    fi
  fi
  echo "launchd: $label"
}

# launchd のジョブを登録する（brew-check: 毎日 10:00 に Homebrew の更新を通知、
# chrome-window-names: 30 秒ごとに Chrome のウィンドウへ profile 名を付ける、
# kill-stale-headless-chrome: 30 分ごとに、親を失って残った Chrome を調べる、
# cctag-spoke: ログインしたときに cctag の Spoke を裏で起動する、
# cctag-spoke-nutmeg: 同じく NUTMEG の Hub につなぐ 2 つ目の Spoke を起動する、
# cctag-update: 毎日 4:00 に cctag の main から Spoke を作り直して入れ替える、
# cc-calendar: ログインしたときに cc-calendar を http://127.0.0.1:18765 で裏で起動する、
# close-stale-claude: 毎日 5:00 に、1 週間使っていない Herdr の claude を /exit で閉じる）
# （plist はリンクではなくコピー。plist を変えたら setup.sh を実行し直す）
mkdir -p "$HOME/Library/LaunchAgents"
for src in "$DOTFILES"/launchd/*.plist; do
  label="$(basename "$src" .plist)"
  PLIST="$HOME/Library/LaunchAgents/$label.plist"
  cp "$src" "$PLIST"
  load_agent "$label" "$PLIST"
done

# Python は uv で管理する（Homebrew の Python は使わない）。uv の Python 3.15 を ~/.local/bin の python / python3 にする
# （Python 製の CLI は Brewfile の uv "..." の行で、brew bundle が uv tool install する）
# ネットワークの不調などで失敗しても、このあとの処理は続ける。
# uv の管理外の ~/.local/bin/python3 が先にあると、uv は警告を出すだけで置き換えないので、出力の警告を見る
if command -v uv >/dev/null; then
  uv python install --default --preview-features python-install-default 3.15 \
    || echo "uv python install に失敗（あとで手で実行する）" >&2
fi

# herdr-core（hc。Herdr アプリが使うターミナルの本体）は Homebrew にないので、公式のインストーラで ~/.local/bin に入れる。
# アプリは Brewfile の cask "herdr-app"。更新するときは、同じインストーラをもう一度実行する。失敗しても、このあとの処理は続ける
if ! command -v herdr-core >/dev/null 2>&1; then
  curl -fsSL https://releases.herdr.dev/core/install.sh | sh \
    || echo "herdr-core のインストールに失敗（あとで手で実行する）" >&2
fi

# files-qt の mod が使う Material Icon Theme のアイコン（約 1,200 個）を落として置く。dotfiles には入れない。失敗しても、このあとの処理は続ける
"$DOTFILES/herdr-app/mods/files-qt/install-icons.sh" || echo "files-qt のアイコンを入れられなかった（あとで手で実行する）" >&2

# md-preview のコードブロックの色付けに使う Shiki を、版を決めて ~/.local/share/herdr-md-preview/ に入れる（mise の Node と npm を使う）。失敗しても続ける
"$DOTFILES/herdr-app/mods/md-preview/install-shiki.sh" || echo "Shiki を入れられなかった（mise install のあとで手で実行する）" >&2

# Claude Code の skill を入れる（~/.claude/skills/ の中身は dotfiles に入れない）
"$DOTFILES/setup-agent-skills.sh"

# SwiftBar（メニューバーにスクリプトの出力を出すアプリ）のプラグインは ~/.config/swiftbar に置く
mkdir -p "$HOME/.config/swiftbar"
defaults write com.ameba.SwiftBar PluginDirectory "$HOME/.config/swiftbar"
echo "swiftbar: plugins in ~/.config/swiftbar"

# localhost のポート一覧の SwiftBar プラグイン（QwerTayu/swiftbar-ports）を clone してあれば、リンクを張る
if [ -x "$HOME/Documents/personal/swiftbar-ports/install.sh" ]; then
  "$HOME/Documents/personal/swiftbar-ports/install.sh"
fi

# 非公開の dotfiles（QwerTayu/dotfiles-private）を clone してあれば、そちらのリンクも張る
if [ -x "$HOME/dotfiles-private/setup.sh" ]; then
  "$HOME/dotfiles-private/setup.sh"
fi
