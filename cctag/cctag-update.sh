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
# スリープから起きた直後は、ネットワークがまだつながっていないことがある。届くまで 5 秒おきに最大 60 秒待つ
# （それでも届かなければ、下の fetch か clone が失敗して通知する）
url="$REPO"; [ -d "$SRC/.git" ] && url=$(git -C "$SRC" remote get-url origin)
for _ in $(seq 12); do
  git ls-remote -q "$url" main >/dev/null 2>&1 && break
  echo "GitHub に届かない。5 秒待つ"
  sleep 5
done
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
  if [ "$(cat "$STATE/held-notified" 2>/dev/null)" != "$new" ] && [ "$(cat "$STATE/installed" 2>/dev/null)" != "$new" ]; then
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

spoke_log() { echo "$HOME/Library/Logs/${1#com.qwertayu.}.log"; }
# プロセスが動いているジョブか（launchctl print は、登録だけされて止まっているジョブにも 0 を返すので pid を見る）
running() { launchctl print "gui/$(id -u)/$1" 2>/dev/null | grep -q 'pid = '; }
# Hub につながっているか（ログの、接続にかかわる最後の行が「登録できた」か）
connected() {
  local log; log=$(spoke_log "$1")
  [ -f "$log" ] && grep -E '\[spoke\] (registered with hub|connecting to|disconnected from hub)' "$log" | tail -n 1 | grep -q 'registered with hub'
}

# 入れ替える前に Hub につながっていたジョブだけを、新しい版でも登録できるかの確かめに使う。
# 片方の Hub が落ちているだけで、新しい版を悪いと決めつけないため。
RUNNING=(); CHECK=()
for label in "${LABELS[@]}"; do
  running "$label" || continue
  RUNNING+=("$label")
  connected "$label" && CHECK+=("$label")
done
if [ "${#CHECK[@]}" = 0 ]; then
  # どの Spoke も Hub につながっていないと、新しい版を確かめられない。通知はせず、次の日にもう一度試す
  echo "見送る: Hub につながっている Spoke がない（動いているジョブ: ${RUNNING[*]:-なし}）"
  exit 0
fi

# 動いているジョブを起動し直し、CHECK のジョブが Hub に登録できたかをログで確かめる
restart() {
  local label log before
  for label in "${RUNNING[@]}"; do
    log=$(spoke_log "$label")
    before=0; [ -f "$log" ] && before=$(wc -l <"$log")
    launchctl kickstart -k "gui/$(id -u)/$label"
    [[ " ${CHECK[*]} " == *" $label "* ]] || continue
    for _ in $(seq 30); do
      tail -n "+$((before + 1))" "$log" 2>/dev/null | grep -q 'registered with hub' && continue 2
      sleep 1
    done
    echo "登録できない: $label"
    return 1
  done
}

cp "$BIN" "$STATE/cctag-spoke.prev" || fail "今のバイナリを退避できないので、入れ替えない（$short）"
install -m 755 "$STATE/cctag-spoke.new" "$BIN" || fail "入れ替えに失敗（$short）"
if ! restart; then
  if install -m 755 "$STATE/cctag-spoke.prev" "$BIN" && restart; then
    fail "新しい Spoke が Hub に登録できないので、元に戻した（$short）"
  fi
  # 元の版でも登録できない。新しい版が悪いのではなく、Spoke が今どこにもつながっていないかもしれない
  fail "元の版に戻したが、Hub に登録できていない。Hub とネットワーク、Spoke のログを確かめる（$short）"
fi

echo "$new" >"$STATE/installed"
echo "入れ替えた: $short"
notify "cctag を更新しました" "$short $subject"
