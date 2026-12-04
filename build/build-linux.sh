#!/bin/bash
# CilantroTab Linux 一键打包（输出架构 = 构建机架构；官方构建为 amd64）
# 用法：在项目根目录执行  bash build/build-linux.sh
# 输出：build/release/CilantroTab-linux-portable.tar.gz（可执行文件 + portable.txt）
# 运行依赖：WebKitGTK（Debian/Ubuntu 系装 libwebkit2gtk-4.1-0）；缺库时程序会退回 Tk 桌面界面。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build"
LOG="$BUILD/build-linux.log"
mkdir -p "$BUILD"
: > "$LOG"

echo "== CilantroTab Linux build =="
echo "project: $ROOT"
echo "arch: $(uname -m)"

# ------------------------------------------------------------ 1. Python
PY=""
for cand in python3 /usr/local/bin/python3; do
  if command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
done
if [ -z "$PY" ]; then
  echo "未找到 python3。请先安装 Python 3.11+（如 sudo apt install python3 python3-pip）"
  exit 1
fi
echo "python: $PY ($($PY --version 2>&1))"

# ------------------------------------------------------------ 2. 依赖
echo "installing deps (pyinstaller, pywebview)..."
if ! "$PY" -m pip install --quiet --upgrade pip pyinstaller pywebview >>"$LOG" 2>&1; then
  echo "system pip refused (PEP 668?); falling back to a build venv..."
  "$PY" -m venv "$BUILD/.venv-build"
  PY="$BUILD/.venv-build/bin/python"
  "$PY" -m pip install --quiet --upgrade pip pyinstaller pywebview >>"$LOG" 2>&1
fi

# ------------------------------------------------------------ 3. PyInstaller
echo "building app (3-5 min)..."
cd "$ROOT/app"
"$PY" -m PyInstaller --noconfirm --clean --onedir --windowed \
  --collect-all webview \
  --name CilantroTab \
  --icon "$ROOT/assets/icon.png" \
  --distpath "$BUILD/dist-linux" --workpath "$BUILD/pyi-work-linux" --specpath "$BUILD" \
  --add-data "$ROOT/app/cilantrotab/web:cilantrotab/web" \
  --add-data "$ROOT/app/cilantrotab/kernel.json:cilantrotab" \
  --add-data "$ROOT/app/cilantrotab/persona_catalog.json:cilantrotab" \
  --add-data "$ROOT/app/cilantrotab/ebwebview-seed.zip:cilantrotab" \
  --add-data "$ROOT/app/cilantrotab/splash-icon.png:cilantrotab" \
  main.py >>"$LOG" 2>&1

BIN="$BUILD/dist-linux/CilantroTab/CilantroTab"
if [ ! -f "$BIN" ]; then
  echo "构建失败，未生成可执行文件，详见日志：$LOG"
  exit 1
fi

# ------------------------------------------------------------ 4. 组装绿色包
REL="$BUILD/release/CilantroTab-linux"
rm -rf "$REL" "$BUILD/release/CilantroTab-linux-portable.tar.gz"
mkdir -p "$REL"
cp -R "$BUILD/dist-linux/CilantroTab/." "$REL/"
chmod +x "$REL/CilantroTab"
touch "$REL/portable.txt"
(cd "$BUILD/release" && tar -czf "CilantroTab-linux-portable.tar.gz" "CilantroTab-linux")

echo ""
echo "== BUILD OK =="
echo "portable tar.gz: $BUILD/release/CilantroTab-linux-portable.tar.gz"
echo "解开后直接运行 ./CilantroTab（portable.txt 在旁 = 绿色模式，数据存在同目录 data/）。"
