# X邮箱

批量管理 Outlook、Gmail、网易邮箱账号的本地工具：粘贴表格自动导入、
点击邮箱查最新邮件、验证码点击复制、绑定状态检测与筛选。

## 目录

- `windows/` — PC 版源码。运行 `windows/build-windows-package.sh`
  生成免安装 zip（内嵌 Python + SQLite，双击 `启动X邮箱.bat`，
  无访问密码，仅本机访问）。
- `android/` — 安卓版源码（APK 内嵌 Python 本地运行，见
  `android/README.md`）。与 PC 版共用同一套后端和界面。

支持 Outlook 令牌、Gmail OAuth 令牌/应用专用密码、网易
163/126/yeah/188/vip 授权码；PC 版另支持谷歌/网易账号密码后台查邮件
（安卓版无此功能，请用授权码/令牌）。

软件启动时会自动读取本仓库的 `version.json` 检测更新，
有新版会在页面顶部提示并给出下载链接；也可点顶栏「检测更新」手动检查。
发布新版时更新 `version.json` 并上传 Release 安装包即可。

基于开源项目 [jiuwovo-ai/xiaopingguo](https://github.com/jiuwovo-ai/xiaopingguo)
二次开发，遵循 GPL-3.0。
