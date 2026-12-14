#!/bin/bash
# setup-agent-skills.sh を、一時フォルダを HOME にし、gh・skillspector を偽のコマンドに替えて動かす。
# macOS の /bin/bash（3.2）と UTF-8 のロケールで動かす（全角の文字が変数名の続きと読まれる形を見つけるため）。
# 実機の ~/.claude/skills には触れない。使い方: ./test-setup-agent-skills.sh（全部通れば 0 で終わる）
set -u
SRC="$(cd "$(dirname "$0")" && pwd)/setup-agent-skills.sh"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
failures=0

# 偽の gh: skill install は --dir の下に <skill 名>/SKILL.md を作る。repo が FAIL_REPO なら失敗する。
# 偽の skillspector: 調べるフォルダの名前が SCAN_BAD に入っていれば 1 で終わる。
mkdir -p "$TMP/bin"
cat >"$TMP/bin/gh" <<'STUB_GH'
#!/bin/bash
[ "$1 $2" = "skill install" ] || exit 0
repo=$3 path=$4 dir=""
shift 4
while [ $# -gt 0 ]; do [ "$1" = --dir ] && dir=$2; shift; done
[ "$repo" = "${FAIL_REPO:-}" ] && { echo "HTTP 404" >&2; exit 1; }
mkdir -p "$dir/${path##*/}" && echo "# $repo" >"$dir/${path##*/}/SKILL.md"
STUB_GH
cat >"$TMP/bin/skillspector" <<'STUB_SCAN'
#!/bin/bash
case " ${SCAN_BAD:-} " in *" ${2##*/} "*) exit 1 ;; esac
exit 0
STUB_SCAN
chmod +x "$TMP/bin/gh" "$TMP/bin/skillspector"

# 1 回分: 新しい HOME とリポジトリの写しを作って動かす。出力を $out、終了コードを $rc に入れる
run() {
  local case_dir="$TMP/case$((++n))"
  mkdir -p "$case_dir/home" "$case_dir/repo/claude"
  cp "$SRC" "$case_dir/repo/"
  printf '%s\n' "a/one skills/one" "b/two skills/two" "c/three skills/three" >"$case_dir/repo/claude/skills.txt"
  HOME_DIR="$case_dir/home"
  out=$(env -i HOME="$HOME_DIR" PATH="$TMP/bin:/usr/bin:/bin" LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 "$@" \
        /bin/bash "$case_dir/repo/setup-agent-skills.sh" 2>&1)
  rc=$?
}
n=0
check() {  # 使い方: check <名前> <条件の結果 0/1>
  if [ "$2" -eq 0 ]; then echo "ok   $1"; else echo "FAIL $1"; echo "$out" | sed 's/^/     /'; failures=$((failures + 1)); fi
}
installed() { [ -f "$HOME_DIR/.claude/skills/$1/SKILL.md" ]; }

# 全部入る。echo の全角の句読点で止まらず、3 つとも入る
run
installed one && installed two && installed three && [ "$rc" -eq 0 ]; check "3 つとも入る" $?

# 点数が高いものは入れず、案内を出して残りを続ける
run SCAN_BAD=two
installed one && ! installed two && installed three && [[ "$out" == *'SKILL_SCAN_ALLOW="two"'* ]]; check "点数が高いものは入れずに続ける" $?

# SKILL_SCAN_ALLOW を付ければ入る
run SCAN_BAD=two SKILL_SCAN_ALLOW=two
installed two; check "SKILL_SCAN_ALLOW で入る" $?

# 1 行の gh skill install が失敗しても（リポジトリがない・rate limit）、残りの行を続ける
run FAIL_REPO=b/two
installed one && ! installed two && installed three && [[ "$out" == *"two (入れられなかった"* ]]; check "gh が失敗しても残りを続ける" $?

# dotfiles-private の一覧も読む。公開の一覧の末尾に改行がなくても、2 つの一覧の行がつながらない
run_private() {
  local case_dir="$TMP/case$((++n))"
  mkdir -p "$case_dir/home" "$case_dir/repo/claude" "$case_dir/private/claude"
  cp "$SRC" "$case_dir/repo/"
  printf '%s' "a/one skills/one" >"$case_dir/repo/claude/skills.txt"
  printf '%s\n' "# 非公開の一覧" "org/lab four" >"$case_dir/private/claude/skills.txt"
  HOME_DIR="$case_dir/home"
  out=$(env -i HOME="$HOME_DIR" PATH="$TMP/bin:/usr/bin:/bin" LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 DOTFILES_PRIVATE="$case_dir/private" \
        /bin/bash "$case_dir/repo/setup-agent-skills.sh" 2>&1)
  rc=$?
}
run_private
installed one && installed four && [ "$rc" -eq 0 ]; check "dotfiles-private の一覧も読む" $?

# dotfiles-private がなくても、公開の一覧だけで動く（run は DOTFILES_PRIVATE を渡さず、HOME に dotfiles-private がない）
run
installed one && [ "$rc" -eq 0 ]; check "dotfiles-private がなくても動く" $?

[ "$failures" -eq 0 ] && echo "全部通った" || { echo "$failures 件失敗"; exit 1; }
