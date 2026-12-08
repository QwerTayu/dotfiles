#!/bin/bash
# cctag の main に新しいコミットがあれば、clone・テスト・ビルドして Spoke（~/.local/bin/cctag-spoke）を入れ替える。
# launchd（launchd/com.qwertayu.cctag-update.plist）が毎日 4:00 に実行する。
#
# - テストが落ちたら入れ替えない。入れ替えたあと Spoke が Hub に登録できなければ、元のバイナリに戻す。
# - ~/.cctag/update-hold があれば入れ替えない（手元で直した版を入れている間など）。main が進んだことだけ通知する。
# - どちらも macOS の通知で知らせる。ログは ~/Library/Logs/cctag-update.log。
# - --dry-run を付けると、update-hold があっても clone・テスト・ビルドまでして、入れ替えずに終わる（失敗したときだけ通知する）。
set -u
dry=0; [ "${1:-}" = --dry-run ] && dry=1

exec >>"$HOME/Library/Logs/cctag-update.log" 2>&1
echo "== $(date '+%Y-%m-%d %H:%M:%S')"

# launchd の PATH には mise（node・npm）や Homebrew（bun）が入らない
export PATH="$HOME/.local/share/mise/shims:$HOME/.local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

REPO=https://github.com/TMLlaboratory/cctag.git
STATE="$HOME/.local/share/cctag-update"   # clone・入れたコミット・ひとつ前のバイナリを置く
SRC="$STATE/cctag"
HOLD="$HOME/.cctag/update-hold"
BIN="$HOME/.local/bin/cctag-spoke"
LABELS=(com.qwertayu.cctag-spoke com.qwertayu.cctag-spoke-nutmeg)

notify() {  # 使い方: notify <タイトル> <本文>
  osascript - "$1" "$2" <<'APPLESCRIPT'
on run argv
  display notification (item 2 of argv) with title (item 1 of argv)
end run
APPLESCRIPT
}

fail() {  # 使い方: fail <理由>。入れたコミットは書き換えないので、次の日にもう一度試す
  echo "失敗: $1"
  notify "cctag の更新に失敗" "$1（~/Library/Logs/cctag-update.log）"
  exit 1
}

mkdir -p "$STATE"
if [ -d "$SRC/.git" ]; then
  git -C "$SRC" fetch -q origin main || fail "git fetch に失敗"
else
  git clone -q "$REPO" "$SRC" || fail "git clone に失敗"
fi
new=$(git -C "$SRC" rev-parse origin/main) || fail "origin/main が読めない"
subject=$(git -C "$SRC" log -1 --format=%s "$new")
short=${new:0:7}

if [ "$dry" = 0 ] && [ -f "$HOLD" ]; then
  # 止めている間は、main が進んだことを 1 コミットにつき 1 回だけ知らせる（直しが入ったかを確かめるきっかけ）
  if [ "$(cat "$STATE/held-notified" 2>/dev/null)" != "$new" ]; then
    notify "cctag の main が進みました（自動更新は止めています）" "$short $subject。直しが入ったら ~/.cctag/update-hold を消す"
    echo "$new" >"$STATE/held-notified"
  fi
  echo "止めている（$HOLD）: main は $short"
  exit 0
fi

if [ "$dry" = 0 ] && [ "$(cat "$STATE/installed" 2>/dev/null)" = "$new" ]; then
  echo "更新なし: $short"
  exit 0
fi

echo "ビルドする: $short $subject"
git -C "$SRC" reset -q --hard "$new" && git -C "$SRC" clean -qfdx -e node_modules || fail "checkout に失敗"
(cd "$SRC" && bun install --frozen-lockfile) || fail "bun install に失敗（$short）"
(cd "$SRC" && npm test) || fail "テストが落ちた（$short）"
(cd "$SRC" && bun build --compile src/spoke/index.ts --outfile "$STATE/cctag-spoke.new") || fail "ビルドに失敗（$short）"
if [ "$dry" = 1 ]; then
  echo "dry-run: $STATE/cctag-spoke.new まで作った（入れ替えない）"
  exit 0
fi

# 動いているジョブだけ起動し直し、Hub に登録できたかをログで確かめる
restart() {
  local label log before
  for label in "${LABELS[@]}"; do
    launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1 || continue
    log="$HOME/Library/Logs/${label#com.qwertayu.}.log"
    before=$(wc -l <"$log" 2>/dev/null || echo 0)
    launchctl kickstart -k "gui/$(id -u)/$label"
    for _ in $(seq 30); do
      tail -n "+$((before + 1))" "$log" 2>/dev/null | grep -q 'registered with hub' && continue 2
      sleep 1
    done
    echo "登録できない: $label"
    return 1
  done
}

cp "$BIN" "$STATE/cctag-spoke.prev" 2>/dev/null
install -m 755 "$STATE/cctag-spoke.new" "$BIN" || fail "入れ替えに失敗（$short）"
if ! restart; then
  install -m 755 "$STATE/cctag-spoke.prev" "$BIN" && restart
  fail "新しい Spoke が Hub に登録できないので、元に戻した（$short）"
fi

echo "$new" >"$STATE/installed"
echo "入れ替えた: $short"
notify "cctag を更新しました" "$short $subject"
