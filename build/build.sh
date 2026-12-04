#!/bin/bash
# CilantroTab macOS 一键打包（Apple 芯片 / Intel 均可构建，输出架构 = 构建机架构）
# 用法：在项目根目录执行  bash build/build.sh
# 输出：build/release/CilantroTab-mac-portable.zip（内含 CilantroTab.app + portable.txt）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build"
LOG="$BUILD/build-mac.log"
mkdir -p "$BUILD"
: > "$LOG"

echo "== CilantroTab macOS build =="
echo "project: $ROOT"

# ------------------------------------------------------------ 1. Python
PY=""
for cand in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
done
if [ -z "$PY" ]; then
  echo "未找到 python3。请先安装 Python 3.11+："
  echo "  有 Homebrew：brew install python@3.12"
  echo "  或去 https://www.python.org/downloads/macos/ 下载官方安装包"
  exit 1
fi
echo "python: $PY ($($PY --version 2>&1))"

# ------------------------------------------------------------ 2. 依赖
echo "installing deps (pyinstaller, pywebview)..."
"$PY" -m pip install --quiet --upgrade pip pyinstaller pywebview >>"$LOG" 2>&1

# ------------------------------------------------------------ 3. 图标 .icns
ICONSET="$BUILD/icon.iconset"
rm -rf "$ICONSET" "$BUILD/icon.icns"
mkdir -p "$ICONSET"
for spec in "16:icon_16x16.png" "32:icon_16x16@2x.png" "32:icon_32x32.png" \
            "64:icon_32x32@2x.png" "128:icon_128x128.png" "256:icon_128x128@2x.png" \
            "256:icon_256x256.png" "512:icon_256x256@2x.png" "512:icon_512x512.png" \
            "1024:icon_512x512@2x.png"; do
  size="${spec%%:*}"; name="${spec##*:}"
  sips -z "$size" "$size" "$ROOT/assets/icon.png" --out "$ICONSET/$name" >>"$LOG" 2>&1
done
iconutil -c icns "$ICONSET" -o "$BUILD/icon.icns"
echo "icon: build/icon.icns"

# ------------------------------------------------------------ 4. PyInstaller
echo "building app (3-5 min)..."
cd "$ROOT/app"
"$PY" -m PyInstaller --noconfirm --clean --onefile --windowed \
  --collect-all webview \
  --name CilantroTab \
  --icon "$BUILD/icon.icns" \
  --distpath "$BUILD/dist" --workpath "$BUILD/pyi-work" --specpath "$BUILD" \
  --add-data "$ROOT/app/cilantrotab/web:cilantrotab/web" \
  --add-data "$ROOT/app/cilantrotab/kernel.json:cilantrotab" \
  --add-data "$ROOT/app/cilantrotab/persona_catalog.json:cilantrotab" \
  --add-data "$ROOT/app/cilantrotab/ebwebview-seed.zip:cilantrotab" \
  --add-data "$ROOT/app/cilantrotab/splash-icon.png:cilantrotab" \
  main.py >>"$LOG" 2>&1

APP="$BUILD/dist/CilantroTab.app"
if [ ! -d "$APP" ]; then
  echo "构建失败，未生成 CilantroTab.app，详见日志：$LOG"
  exit 1
fi

# ------------------------------------------------------------ 5. 组装绿色包
REL="$BUILD/release/CilantroTab-mac"
rm -rf "$BUILD/release"
mkdir -p "$REL"
cp -R "$APP" "$REL/"
touch "$REL/portable.txt"
cp "$BUILD/MAC-README.txt" "$REL/使用说明-Mac.txt" 2>/dev/null || true
(cd "$BUILD/release" && zip -qr "CilantroTab-mac-portable.zip" "CilantroTab-mac")

echo ""
echo "== BUILD OK =="
echo "app: $APP"
echo "portable zip: $BUILD/release/CilantroTab-mac-portable.zip"
echo "把 zip 解开，将 CilantroTab.app 拖到任意目录即可运行（portable.txt 在 .app 旁 = 绿色模式，数据存在同目录 data/）。"
