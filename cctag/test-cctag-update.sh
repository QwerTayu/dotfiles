#!/bin/bash
# cctag-update.sh を、一時フォルダを HOME にし、launchctl・osascript・bun・npm・sleep を偽のコマンドに替えて動かす。
# 実機の Spoke・launchd・~/.local/bin には触れない。使い方: cctag/test-cctag-update.sh（全部通れば 0 で終わる）
set -u
SCRIPT="$(cd "$(dirname "$0")" && pwd)/cctag-update.sh"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
failures=0

# 偽のコマンド。呼ばれた内容は $HOME/calls に書く。動きは環境変数で決める:
#   RUNNING_JOBS  pid のあるジョブ（ラベルの末尾、空白区切り。例 "cctag-spoke cctag-spoke-nutmeg"）
#   LOADED_JOBS   登録されているが止まっているジョブ
#   HUB_DOWN      起動し直しても Hub に登録できないジョブ（Hub が落ちている）
#   NPM_FAIL      npm test の終了コード
#   NEW_BIN       bun build が作るバイナリの中身（BAD なら、どの Hub にも登録できない）
make_stubs() {
  local d=$1
  mkdir -p "$d"
  cat >"$d/launchctl" <<'STUB_LAUNCHCTL'
#!/bin/bash
echo "launchctl $*" >>"$HOME/calls"
case "$1" in
  print)
    l=${2##*/com.qwertayu.}
    if [[ " ${RUNNING_JOBS:-} " == *" $l "* ]]; then echo "	state = running"; echo "	pid = 4242"
    elif [[ " ${LOADED_JOBS:-} " == *" $l "* ]]; then echo "	state = not running"
    else exit 113; fi ;;
  kickstart)
    l=${3##*/com.qwertayu.}; log="$HOME/Library/Logs/$l.log"
    echo "[spoke] connecting to hub" >>"$log"
    if [ "$(cat "$HOME/.local/bin/cctag-spoke")" != BAD ] && [[ " ${HUB_DOWN:-} " != *" $l "* ]]; then
      echo "[spoke] registered with hub" >>"$log"
    fi ;;
esac
exit 0
STUB_LAUNCHCTL
  cat >"$d/osascript" <<'STUB_OSASCRIPT'
#!/bin/bash
cat >/dev/null; echo "notify: $2 | $3" >>"$HOME/calls"
STUB_OSASCRIPT
  cat >"$d/bun" <<'STUB_BUN'
#!/bin/bash
echo "bun $*" >>"$HOME/calls"
[ "$1" = build ] && echo "${NEW_BIN:-NEW}" >"${@: -1}"
exit 0
STUB_BUN
  cat >"$d/npm" <<'STUB_NPM'
#!/bin/bash
echo "npm $*" >>"$HOME/calls"; exit "${NPM_FAIL:-0}"
STUB_NPM
  printf '#!/bin/bash\necho "sleep $*" >>"$HOME/calls"\nexit 0\n' >"$d/sleep"
  chmod +x "$d"/*
}

# cctag の代わりの小さなリポジトリ（origin）。main に 1 コミットだけある
ORIGIN="$TMP/origin.git"
git init -q --bare -b main "$ORIGIN"
git clone -q "$ORIGIN" "$TMP/seed" 2>/dev/null
git -C "$TMP/seed" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m "fix something"
git -C "$TMP/seed" push -q origin main
MAIN=$(git -C "$TMP/seed" rev-parse HEAD)

# 使い方: fresh <名前>。HOME を作り、Spoke は OLD、clone は済み、TMLlab と NUTMEG の Spoke は Hub につながっている状態にする
fresh() {
  H="$TMP/$1"
  mkdir -p "$H/.local/bin" "$H/Library/Logs" "$H/.cctag" "$H/.local/share/cctag-update"
  make_stubs "$H/.local/share/mise/shims"
  echo OLD >"$H/.local/bin/cctag-spoke"; chmod 755 "$H/.local/bin/cctag-spoke"
  git clone -q "$ORIGIN" "$H/.local/share/cctag-update/cctag"
  for l in cctag-spoke cctag-spoke-nutmeg; do
    printf '[spoke] connecting to hub\n[spoke] registered with hub\n' >"$H/Library/Logs/$l.log"
  done
}
run() { : >"$H/calls"; HOME="$H" bash "$SCRIPT" "$@"; code=$?; }

check() {  # 使い方: check <説明> <条件のコマンド...>
  local what=$1; shift
  if "$@"; then echo "ok   $what"; else echo "FAIL $what"; failures=$((failures + 1)); fi
}
bin_is() { [ "$(cat "$H/.local/bin/cctag-spoke")" = "$1" ]; }
installed_is() { [ "$(cat "$H/.local/share/cctag-update/installed" 2>/dev/null)" = "$1" ]; }
notified() { grep -q "^notify: .*$1" "$H/calls"; }
not_notified() { ! grep -q '^notify:' "$H/calls"; }
kicked() { grep -q "kickstart -k .*com.qwertayu.$1\$" "$H/calls"; }

export RUNNING_JOBS="cctag-spoke cctag-spoke-nutmeg" LOADED_JOBS="" HUB_DOWN="" NPM_FAIL=0 NEW_BIN=NEW

echo "# 正常: 2 つとも入れ替えて起動し直す"
fresh normal; run
check "終了コード 0" [ "$code" = 0 ]
check "新しい版に入れ替わる" bin_is NEW
check "入れたコミットを残す" installed_is "$MAIN"
check "更新の通知" notified "cctag を更新しました"
check "TMLlab を起動し直す" kicked cctag-spoke
check "NUTMEG を起動し直す" kicked cctag-spoke-nutmeg

echo "# R1: 登録だけされて止まっているジョブは、起動し直さず、確かめにも使わない"
fresh loaded-only; RUNNING_JOBS="cctag-spoke" LOADED_JOBS="cctag-spoke-nutmeg" run
check "新しい版に入れ替わる" bin_is NEW
check "入れたコミットを残す" installed_is "$MAIN"
check "止まっている NUTMEG は起動し直さない" eval '! kicked cctag-spoke-nutmeg'

echo "# R1: 入れ替える前から Hub に登録できていなかった Spoke は、確かめに使わない"
fresh hub-down; echo "[spoke] disconnected from hub (code 1006: )" >>"$H/Library/Logs/cctag-spoke-nutmeg.log"
HUB_DOWN="cctag-spoke-nutmeg" run
check "新しい版に入れ替わる" bin_is NEW
check "入れたコミットを残す" installed_is "$MAIN"
check "更新の通知" notified "cctag を更新しました"

echo "# R1: どの Spoke も Hub につながっていなければ、入れ替えを見送る（通知しない）"
fresh none-connected
for l in cctag-spoke cctag-spoke-nutmeg; do echo "[spoke] disconnected from hub (code 1006: )" >>"$H/Library/Logs/$l.log"; done
run
check "終了コード 0" [ "$code" = 0 ]
check "元の版のまま" bin_is OLD
check "入れたコミットは書かない（次の日にもう一度試す）" installed_is ""
check "通知しない" not_notified

echo "# 新しい版が登録できなければ、元に戻す"
fresh bad; NEW_BIN=BAD run
check "終了コード 1" [ "$code" = 1 ]
check "元の版に戻る" bin_is OLD
check "入れたコミットは書かない" installed_is ""
check "元に戻した通知" notified "元に戻した"

echo "# R3: 元の版に戻しても登録できなければ、そう通知する（入れ替えたあとに Hub が落ちた）"
fresh down-after; HUB_DOWN="cctag-spoke" run
check "終了コード 1" [ "$code" = 1 ]
check "元の版に戻る" bin_is OLD
check "戻しても登録できない通知" notified "元の版に戻したが、Hub に登録できていない"
check "「元に戻した」だけの通知は出さない" eval '! notified "登録できないので、元に戻した"'

echo "# R2: 今のバイナリを退避できなければ、入れ替えない"
fresh no-backup; echo STALE >"$H/.local/share/cctag-update/cctag-spoke.prev"
chmod 000 "$H/.local/bin/cctag-spoke"; NEW_BIN=BAD run; chmod 755 "$H/.local/bin/cctag-spoke"
check "終了コード 1" [ "$code" = 1 ]
check "元の版のまま" bin_is OLD
check "退避できない通知" notified "退避できない"
check "起動し直さない" eval '! grep -q kickstart "$H/calls"'

echo "# テストが落ちたら入れ替えない"
fresh npm-fail; NPM_FAIL=1 run
check "元の版のまま" bin_is OLD
check "テストが落ちた通知" notified "テストが落ちた"

echo "# 止めている間は入れ替えず、main が進んだことを 1 回だけ通知する"
fresh hold; touch "$H/.cctag/update-hold"; run
check "元の版のまま" bin_is OLD
check "main が進んだ通知" notified "main が進みました"
run
check "2 回目は通知しない" not_notified

echo "# R6: 確かめに使わない Spoke のログがなくても、エラーの行を出さない"
fresh no-log; rm "$H/Library/Logs/cctag-spoke-nutmeg.log"; run
check "新しい版に入れ替わる" bin_is NEW
check "ログに No such file の行がない" eval '! grep -q "No such file" "$H/Library/Logs/cctag-update.log"'

echo "# R5: 入れてある版と main が同じなら、止めても「main が進みました」と通知しない"
fresh hold-same; echo "$MAIN" >"$H/.local/share/cctag-update/installed"; touch "$H/.cctag/update-hold"; run
check "終了コード 0" [ "$code" = 0 ]
check "通知しない" not_notified

echo "# R4: GitHub に届かなければ最大 60 秒待ち、それでも届かなければ fetch の失敗を通知する"
fresh offline; mv "$ORIGIN" "$ORIGIN.away"; run; mv "$ORIGIN.away" "$ORIGIN"
check "終了コード 1" [ "$code" = 1 ]
check "5 秒ずつ 12 回待つ" [ "$(grep -c '^sleep 5$' "$H/calls")" = 12 ]
check "fetch の失敗を通知" notified "git fetch に失敗"
check "元の版のまま" bin_is OLD

echo "# R4: 届くときは待たない"
fresh online; run
check "待たない" eval '! grep -q "^sleep 5$" "$H/calls"'

echo
if [ "$failures" = 0 ]; then echo "全部通った"; else echo "$failures 件失敗"; exit 1; fi
