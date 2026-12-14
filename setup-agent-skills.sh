#!/bin/bash
# Claude Code の global skill（~/.claude/skills/）を入れる。setup.sh から呼ばれる。
# ~/.claude/skills/ の中身は dotfiles に入れず、ここで毎回作り直す。
# 何度実行しても安全。更新はしない（他人の skill は `gh skill update --all` を手で実行する）。
set -eu
DOTFILES="$(cd "$(dirname "$0")" && pwd)"
SKILLS="$HOME/.claude/skills"
mkdir -p "$SKILLS"

# Herdr アプリと herdr-core: 公式の説明書を本体が出力する。出力に frontmatter がないので、名前と説明を先頭に足して skill にする
# （core が止まっているときに hc --skill が core を起動するかは確かめていない。claude の中から実行するときは、先に Herdr アプリを開いておく）
write_skill() {  # 使い方: write_skill <名前> <説明> <コマンド...>
  local name="$1" desc="$2"
  shift 2
  mkdir -p "$SKILLS/$name"
  { printf -- '---\nname: %s\ndescription: "%s"\n---\n\n' "$name" "$desc"; "$@"; } > "$SKILLS/$name/SKILL.md"
  echo "skill: $name ($*)"
}
if command -v herdr-app >/dev/null 2>&1; then
  write_skill herdr-app "Drive the Herdr desktop app window: spaces, tabs, panes, layouts, keys and mods. Use when the user mentions the Herdr app or asks to change what the Herdr window shows. For starting, reading or messaging terminals and agents, use the herdr-core skill (hc)." herdr-app --skill
fi
if command -v hc >/dev/null 2>&1; then
  write_skill herdr-core "Run and control persistent terminals and coding agents with hc (herdr-core), the core behind the Herdr app: run, ls, get, read, send, wait, keys, attach. Use when the user mentions hc, herdr-core or the Herdr app's terminals and agents." hc --skill
fi

# 他人の skill: claude/skills.txt（と dotfiles-private の claude/skills.txt）の各行を gh skill install で入れる
# 入れる前に、一時フォルダに入れて SkillSpector（skillspector scan --no-llm）で調べる。
# 点数が 50 を超えたら（終了コード 1）・調べられなかったら（2）入れない。中身を読んで入れてよいと決めたら、
# SKILL_SCAN_ALLOW="<名前> ..." を付けて実行し直す（2026-12-11）
# --dir で入れたものは、--agent claude-code --scope user で入れたものと中身が同じ（frontmatter の metadata も同じ）
# 非公開のリポジトリ（研究室の Organization など）の skill は、名前を公開しないよう ~/dotfiles-private/claude/skills.txt に書く。
# 書き方は同じで、あれば続けて読む（2026-12-14）
lists=""
for f in "$DOTFILES/claude/skills.txt" "${DOTFILES_PRIVATE:-$HOME/dotfiles-private}/claude/skills.txt"; do
  [ -f "$f" ] && lists="$lists $f"
done
if [ -n "$lists" ] && command -v gh >/dev/null 2>&1; then
  tmp="$(mktemp -d)"
  trap 'rc=$?; rm -rf "$tmp"; exit $rc' EXIT  # bash 3.2 では、trap の終了コードが元の失敗を上書きするので残す
  while read -r repo path pin _; do
    case "$repo" in ''|'#'*) continue ;; esac
    name="$(basename "$path")"
    if [ -e "$SKILLS/$name" ]; then
      echo "skill: $name (already installed)"
      continue
    fi
    if ! command -v skillspector >/dev/null 2>&1; then
      echo "skill: $name (skip: skillspector がない。brew bundle で入れてから実行し直す)"
      continue
    fi
    # 1 行が失敗しても（リポジトリがない・rate limit など）、残りの行と自作の skill を続ける
    if ! gh skill install "$repo" "$path" --dir "$tmp" ${pin:+--pin "$pin"} </dev/null; then
      echo "skill: $name (入れられなかった: gh skill install が失敗した。上のエラーを見る)"
      rm -rf "${tmp:?}/$name"
      continue
    fi
    status=0
    skillspector scan "$tmp/$name" --no-llm </dev/null || status=$?
    case " ${SKILL_SCAN_ALLOW:-} " in *" $name "*) allow=1 ;; *) allow=0 ;; esac
    if [ "$status" -ne 0 ] && [ "$allow" -ne 1 ]; then
      echo "skill: $name (入れなかった: skillspector の終了コード ${status}。上の指摘を読み、入れるなら SKILL_SCAN_ALLOW=\"$name\" を付けて実行し直す)"
      rm -rf "${tmp:?}/$name"
      continue
    fi
    mv "$tmp/$name" "$SKILLS/$name"
    echo "skill: $name (${repo}、skillspector の終了コード ${status})"
  done < <(awk 1 $lists)  # awk 1 は、末尾に改行のないファイルにも改行を足して、次のファイルの 1 行目とつながらないようにする。パスに空白はない前提
fi

# 自作の skill: 自分のリポジトリを clone して、skills/<名前>/ を ~/.claude/skills/<名前> にリンクする
# 編集をすぐ反映させたいので、gh skill のコピーではなくリンクにする
OWN_REPO="QwerTayu/personal-agent-skills"
OWN_DIR="$HOME/Documents/personal/personal-agent-skills"
if [ ! -d "$OWN_DIR" ] && command -v gh >/dev/null 2>&1; then
  mkdir -p "$(dirname "$OWN_DIR")"
  gh repo clone "$OWN_REPO" "$OWN_DIR"
fi
if [ -d "$OWN_DIR/skills" ]; then
  for dir in "$OWN_DIR"/skills/*/; do
    [ -f "$dir/SKILL.md" ] || continue
    name="$(basename "$dir")"
    target="$SKILLS/$name"
    if [ -e "$target" ] && [ ! -L "$target" ]; then
      echo "skill: $name (skip: $target は普通のフォルダ)"
      continue
    fi
    ln -sfn "${dir%/}" "$target"
    echo "skill: $name (link → $OWN_REPO)"
  done
fi
