#!/bin/sh
# Rebuild the lab variant with an isolated Python environment. No cloud keys.
set -eu
cd "$(dirname "$0")/.."
if [ "${1:-}" != "--package-only" ]; then
    command -v uv >/dev/null
    uv venv --allow-existing --python 3.13 .venv
    export UV_DEFAULT_INDEX=https://pypi.org/simple
    scripts/install.sh --brain
    uv pip install --python .venv/bin/python -e '.[lab]'
    uv pip check --python .venv/bin/python
    models="$HOME/Library/Application Support/Freefall/Models"
    mkdir -p "$models"
    HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 .venv/bin/python - <<'PYTHON'
from huggingface_hub import snapshot_download
from freefall.audio.local_qwen import _ROOT
snapshot_download("mlx-community/Qwen3-ASR-1.7B-8bit", revision="a8379a2e2f9e313c9292cdf1af4055ab56d50d55",
                  local_dir=_ROOT/"Qwen3-ASR-1.7B-8bit",
                  allow_patterns=["*.safetensors","*.json","*.txt","*.jinja","*.tiktoken"])
PYTHON
    .venv/bin/python scripts/build_wake_bank.py
    (cd app && nice -n 12 swift build -j 3 -c release --product FreefallApp)
fi
cd app
bin="$(swift build -c release --show-bin-path)/FreefallApp"
test -x "$bin"
mkdir -p build
tmpapp=$(mktemp -d build/lab.XXXXXX)
dest="$tmpapp/Freefall.app"
mkdir -p "$dest/Contents/MacOS" "$dest/Contents/Resources"
cp "$bin" "$dest/Contents/MacOS/Freefall"
/usr/bin/say -v Kyoko -r 220 -o "$dest/Contents/Resources/Hai.aiff" "はい" || rm -f "$dest/Contents/Resources/Hai.aiff"
cp Resources/AppIcon.icns "$dest/Contents/Resources"
plist="$dest/Contents/Info.plist"
cp Resources/Freefall-Info.plist "$plist"
bundle=$(../.venv/bin/python -c 'import json,pathlib; p=pathlib.Path.home()/"Library/Application Support/Freefall/Private/config.json"; print((json.loads(p.read_text()) if p.exists() else {}).get("bundle","ai.freefall.app.local"))')
plutil -replace CFBundleIdentifier -string "$bundle" "$plist"
plutil -replace NSScreenCaptureUsageDescription -string "画面を Mac で読み取り、指示を出したときに文字と位置を設定した推論先 に伝えます。" "$plist"
plutil -replace NSMicrophoneUsageDescription -string "音声指示を Mac 上の Qwen3-ASR で日本語の文字に変換します。" "$plist"
plutil -replace NSAccessibilityUsageDescription -string "許可したモードでボタンを押したり、文字を入力したりします。" "$plist"
printf 'APPL????' > "$dest/Contents/PkgInfo"
plutil -lint "$plist"
codesign --force --options runtime --entitlements Resources/Freefall.entitlements --sign - "$dest"
codesign --verify --strict "$dest"
if [ -e build/Freefall.app ]; then
    mv build/Freefall.app "$tmpapp/previous.app"
fi
mv "$dest" build/Freefall.app
rmdir "$tmpapp" 2>/dev/null || true
echo "Prepared app/build/Freefall.app"
