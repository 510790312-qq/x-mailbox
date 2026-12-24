# X邮箱 Android

安卓版 X邮箱：与 Windows 版相同的后端（Flask + SQLite）和前端界面，
通过 Chaquopy 把 Python 3.12 内嵌进 APK，App 内在 127.0.0.1 启动
本地服务，WebView 显示界面。无访问密码（服务只在 App 内部可达），
账号数据保存在 App 私有目录，卸载 App 会删除数据。

## 与 Windows 版的差异

- Outlook 令牌、Gmail OAuth 令牌、IMAP（网易授权码、Gmail 应用专用
  密码等）查邮件均可使用，手机可直连 IMAP 993 端口。
- 谷歌/网易「账号密码后台网页登录」在安卓上不可用（没有可后台驱动的
  Chrome/Edge），这类账号请改用授权码/应用专用密码/令牌导入。

## 构建

`./build-android.sh`（工具链在 `~/workspace/android-build`：JDK 17、
Android SDK 35、Gradle 8.13、本地 Maven 仓库、签名 keystore）。
产物：`app/build/outputs/apk/release/app-release.apk`，
包名 `com.freddy.xmailbox`，minSdk 24，仅 arm64-v8a（1.6.34 起去掉 x86_64 瘦身约 15MB，x86 设备/模拟器装不了）。

## 底部导航

底部导航参考 freddy 自己的
[bodle-voice（X配音）](https://github.com/510790312-qq/bodle-voice)
v1.1.13（2026-12-24 他指定参考该项目导航栏）：其 `glass` 包
FloatingBottomBar 组件复制到 `com.freddy.xmailbox.glass`（文件头保留
Apache-2.0 署名：源自 compose-miuix-ui/miuix 示例与
Kyant0/AndroidLiquidGlass），依赖 `io.github.kyant0:backdrop:1.0.0`
（Apache-2.0）。宿主 `com.freddy.xmailbox.NavHost` 按 X配音原样
挂载：真实页面内容 `AndroidView + layerBackdrop` 记录为 backdrop
层（以页面底色播种），组件 lens 着色器折射底下内容、中间透出；
`surfaceContainer` 深色 #17171A、`containerAlpha` 由设置透明度
滑杆经 X配音的 alphaFromTransparency 公式换算。X邮箱适配只有：
六个 tab、白字默认/选中主题色、深色玻璃胶囊（两种模式一致）。
不再做快照截条/镜像/边缘延伸模拟透视。

## 2FA 扫码

原生扫码（Camera2 预览 + ZXing core 3.5.3 解码，Apache-2.0，
`com.freddy.xmailbox.ScanActivity`）：点「扫描添加」申请相机权限，
扫到 otpauth 二维码自动导入。WebView getUserMedia 在真机上报权限
错误，故安卓不再走 WebView 相机；PC 端仍用浏览器摄像头 + jsQR。
