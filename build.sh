#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
app="${APP_PATH:-$HOME/Applications/小澜.app}"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
bundle="$tmp/小澜.app"
mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources" "$tmp/Voice.iconset" "$(dirname "$app")"
swiftc -swift-version 5 -O -target arm64-apple-macos14.0 Sources/*.swift -o "$bundle/Contents/MacOS/XiaoLan"
swift scripts/icon.swift "$tmp/Voice.iconset"
iconutil -c icns "$tmp/Voice.iconset" -o "$bundle/Contents/Resources/Voice.icns"
.venv/bin/python - "$bundle" <<'PY'
from pathlib import Path
import sys, plistlib
info = dict(CFBundleName='小澜',CFBundleDisplayName='小澜',CFBundleExecutable='XiaoLan',
    CFBundleIdentifier='local.duplexvoice.xiaolan',CFBundleShortVersionString='0.1',CFBundleVersion='1',
    CFBundlePackageType='APPL',CFBundleIconFile='Voice',CFBundleDevelopmentRegion='zh_CN',
    LSMinimumSystemVersion='14.0',NSHighResolutionCapable=True,
    NSMicrophoneUsageDescription='开启对话后，小澜在本机识别你的语音，并在你说话时暂停播报。',
    ProjectRoot=str(Path.cwd()))
with (Path(sys.argv[1])/'Contents/Info.plist').open('wb') as f: plistlib.dump(info,f)
PY
codesign --force --sign - "$bundle"
if [ -e "$app" ] && [ "$(plutil -extract CFBundleIdentifier raw "$app/Contents/Info.plist")" != 'local.duplexvoice.xiaolan' ]; then
  echo "安装目录已有同名应用，请指定 APP_PATH" >&2; exit 1
fi
ditto "$bundle" "$app"
codesign --verify --strict "$app"
echo "$app"
