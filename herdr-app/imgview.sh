#!/bin/bash
# 画像を、Herdr アプリの今のペインの右に開く（mod の image-view）。
# 使い方: imgview <ファイル> [down]（down で下に開く）
set -eu
if [ $# -lt 1 ] || [ ! -f "$1" ]; then
  echo "使い方: imgview <ファイル> [down]" >&2
  exit 1
fi
file=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
direction=${2:-right}
args=$(/usr/bin/python3 -I -c 'import json,sys; print(json.dumps({"direction": sys.argv[2], "mod": "image-view", "props": {"file": sys.argv[1]}}))' "$file" "$direction")
herdr-app do pane.split "$args" >/dev/null
