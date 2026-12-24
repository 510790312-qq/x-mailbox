#!/usr/bin/env bash
# Build the all-in-one Windows package (no Python/PostgreSQL install needed
# on the target machine): embeddable CPython + Windows wheels + app code
# with embedded SQLite. Run from the repo root on Linux.
set -euo pipefail

PY_VERSION="${PY_VERSION:-3.12.10}"
BUILD_DIR="${BUILD_DIR:-$HOME/workspace/xiaopingguo-windows-build}"
PKG_NAME="x-mailbox-windows"
PKG_DIR="$BUILD_DIR/$PKG_NAME"
OUT_ZIP="${OUT_ZIP:-$HOME/workspace/your_files/$PKG_NAME-nopassword-v45.zip}"

mkdir -p "$BUILD_DIR" "$(dirname "$OUT_ZIP")"
cd "$BUILD_DIR"
if [ ! -f python-embed.zip ]; then
  curl -fsSL -o python-embed.zip \
    "https://www.python.org/ftp/python/$PY_VERSION/python-$PY_VERSION-embed-amd64.zip"
fi

rm -rf "$PKG_DIR"
mkdir -p "$PKG_DIR/python" "$PKG_DIR/app" "$PKG_DIR/data"

# 1. Embeddable Python
python3 -c "
import zipfile
zipfile.ZipFile('python-embed.zip').extractall('$PKG_DIR/python')
"
# Enable site-packages + app dir in the embeddable interpreter
cat > "$PKG_DIR/python/python312._pth" <<'PTH'
python312.zip
.
Lib\site-packages
..\app
import site
PTH

# 2. Windows dependencies (binary wheels only, no psycopg: SQLite is used)
python3 -m pip install --quiet --target "$PKG_DIR/python/Lib/site-packages" \
  --platform win_amd64 --python-version 3.12 --implementation cp \
  --abi cp312 --only-binary=:all: \
  "flask>=3.1,<4" "waitress>=3" "cryptography" "requests"

# Slim: pip pre-compiles __pycache__ (~5MB raw) into site-packages and
# the embeddable zip ships a signature catalog; neither is needed at
# runtime (Python recompiles .pyc on first run, or runs from .py).
find "$PKG_DIR/python/Lib/site-packages" -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null || true
rm -f "$PKG_DIR/python/python.cat" "$PKG_DIR/python/_msi.pyd" \
  "$PKG_DIR/python/winsound.pyd" "$PKG_DIR/python/_wmi.pyd"
rm -rf "$PKG_DIR/python/Lib/site-packages/certifi/tests"
# Drop stdlib modules nothing in the app or its dependencies imports
# (checked by grep: only werkzeug's debug helper lazily imports pydoc
# itself, which stays; its topic data goes).
PKG_DIR="$PKG_DIR" python3 - <<'PYEOF'
import os, zipfile
from pathlib import Path
stdlib = Path(os.environ["PKG_DIR"]) / "python/python312.zip"
drop = ("lib2to3/", "pydoc_data/", "unittest/", "xmlrpc/",
        "doctest.pyc", "msilib/", "mailbox.pyc")
tmp = stdlib.with_suffix(".zip.tmp")
with zipfile.ZipFile(stdlib) as src, zipfile.ZipFile(
        tmp, "w", zipfile.ZIP_DEFLATED) as dst:
    for item in src.infolist():
        if not item.filename.startswith(drop):
            dst.writestr(item, src.read(item.filename))
tmp.replace(stdlib)
PYEOF

# 3. App code (modified: Outlook REST + SQLite + smart table import)
cp -r "$HOME/workspace/xiaopingguo/mail_manager" "$PKG_DIR/app/"
cp "$HOME/workspace/xiaopingguo/launcher.py" "$PKG_DIR/app/"
cp "$HOME/workspace/xiaopingguo/LICENSE" "$PKG_DIR/"
find "$PKG_DIR/app" -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null || true

# 4. Launcher batch file + instructions (CRLF for Windows)
python3 - <<'PY'
from pathlib import Path
import os
pkg = Path(os.environ["PKG_DIR"]) if "PKG_DIR" in os.environ else None
PY
PKG_DIR="$PKG_DIR" python3 - <<'PY'
from pathlib import Path
import os
pkg = Path(os.environ["PKG_DIR"])
bat = (
    "@echo off\r\n"
    "chcp 65001 >nul\r\n"
    "title X邮箱\r\n"
    "cd /d %~dp0\r\n"
    "python\\python.exe app\\launcher.py\r\n"
    "echo.\r\n"
    "echo 服务已停止，按任意键关闭窗口\r\n"
    "pause >nul\r\n"
)
(pkg / "启动X邮箱.bat").write_bytes(bat.encode("utf-8"))
# Windowless entry for the zip package: pythonw has no console.
vbs = (
    'Set shell = CreateObject("WScript.Shell")\r\n'
    'shell.CurrentDirectory = CreateObject("Scripting.FileSystemObject")'
    '.GetParentFolderName(WScript.ScriptFullName)\r\n'
    'shell.Run "python\\pythonw.exe app\\launcher.py", 0, False\r\n'
)
(pkg / "启动X邮箱.vbs").write_bytes(vbs.encode("utf-8"))
readme = """X邮箱（Windows 一体包）
================================

使用方法
0. 用安装包升级时会自动关闭正在运行的旧版，不用手动退出；解压版升级前先在旧版页面右上角点「退出 X邮箱」。重复双击只会打开已有页面，不会报错。
1. 解压整个压缩包到任意文件夹（不要在压缩包里直接运行，也不要直接打开里面的 html 文件）。
   升级时把新版解压到旧版文件夹旁边（同一个上级文件夹里）即可，
   首次启动会自动把旧版 data 里的账号数据迁移过来，不用再手动复制。
2. 双击「启动X邮箱.vbs」（无黑色窗口，直接打开浏览器；bat 是带黑窗口的调试入口）。
3. 浏览器会自动打开 http://127.0.0.1:5000 ，无需密码，直接查看。
4. 登录后点「导入账号」，把表格数据整片粘贴进去即可：
   - Excel 里复制的表格（Tab 分隔）、竖线/逗号分隔都可以
   - 带表头会自动按列名对齐，列顺序不限，多余列忽略
   - Outlook 需要四列：邮箱、密码、Client ID、Refresh Token；Gmail 还需 Client Secret（GOCSPX- 开头）一列
   - 网易邮箱（163/126/yeah/188/vip）：邮箱----客户端授权码 两列最稳定
     （也可带辅助邮箱第三列），导入前先在网易网页邮箱设置里开启
     IMAP 服务并生成客户端授权码。用 邮箱----网页登录密码 导入也可以，
     查邮件时会自动改用后台网页登录（不弹窗），但网易可能要求
     滑块/短信验证，被拦截时请改用授权码。
   - 粘贴后下方会预览识别到的账号数量和邮箱，确认无误再点「安全导入」
5. 查最新邮件：点账号列表里的邮箱地址；邮箱后面的「复制」按钮可复制邮箱。页面会自适应窗口大小。「全部账号」卡片里的 Outlook/163/126/yeah.net/188/vip邮箱按钮可按类型筛选下面的邮箱，再点一次或点「显示全部」恢复全部。
6. 获取验证码：点账号行操作里的「刷新邮件」，或点账号清单上方的
   「一键刷新邮件」（未选择账号时刷新全部，已选择时只刷新所选）。
   验证码会显示在「验证码」列，点击验证码即可复制；
   账号列表默认每页显示 100 个，邮箱页头后会显示本页邮箱数量；
   验证码下方会显示收到验证码的时间（时间不可复制）。
7. 已绑定邮箱会标红；点击上方「已经绑定」数量只显示已绑定邮箱，
   再点一次显示全部。点击「令牌失效」里的「一键删除失效令牌」
   可删除全部令牌失效账号（删除前会确认数量）。
8. 退出：在页面右上角点「退出 X邮箱」，服务即停止（刷新页面打不开就是已退出）。启动日志在 data/launcher.log。

说明
- 不用安装 Python、PostgreSQL 或任何其他软件，全部已打包。
- 数据保存在 data 文件夹（mail.db + secrets.json），备份/迁移时
  复制整个文件夹即可；请勿把 data 文件夹发给别人，里面有账号凭据。
- 服务只监听本机 127.0.0.1，局域网/公网访问不到，相对安全。
- 如需换端口：先在命令行 set XIAOPINGGUO_PORT=8080 再运行 bat。
- 杀毒软件可能对陌生的 python.exe 弹窗，选择允许即可；
  本包的 Python 来自 python.org 官方 embeddable 发行版。
"""
(pkg / "使用说明.txt").write_bytes(readme.replace("\n", "\r\n").encode("utf-8"))
PY

# 5. Zip it
rm -f "$OUT_ZIP"
python3 - <<PY
import zipfile
from pathlib import Path
pkg = Path("$PKG_DIR")
out = Path("$OUT_ZIP")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for path in sorted(pkg.rglob("*")):
        if path.is_file():
            z.write(path, Path("$PKG_NAME") / path.relative_to(pkg))
print(out, out.stat().st_size)
PY
sha256sum "$OUT_ZIP"
ls -lh "$OUT_ZIP"
