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
包名 `com.freddy.xmailbox`，minSdk 24，arm64-v8a + x86_64。

## 底部导航

底部导航是原样复制自
[Taocrypt/MicMask](https://github.com/Taocrypt/MicMask)（GPL-3.0）的
`ui2/glass` FloatingBottomBar 胶囊（源自 Kyant0/AndroidLiquidGlass，
Apache-2.0），宿主在 `com.freddy.xmailbox.NavHost`。胶囊形状、水滴
滑动/按压放大不改；只改中间透明：宿主主题把 surfaceContainer 设为
透明且不给组件 backdrop（空 backdrop 被其着色器采样渲染成不透明黑，
1.6.25 真机纯黑），中间透出底下页面，玻璃感只在外描边一圈亮边
（宿主绘制），透明度滑杆控制中间极淡衬底。组件文件有一处最小本地
修改（文件头已注明）：无 backdrop 时用 graphicsLayer 按原公式补回
胶囊/水滴按压放大。1.6.26 的宿主自建胶囊已被否决并删除。

## 2FA 扫码

原生扫码（Camera2 预览 + ZXing core 3.5.3 解码，Apache-2.0，
`com.freddy.xmailbox.ScanActivity`）：点「扫描添加」申请相机权限，
扫到 otpauth 二维码自动导入。WebView getUserMedia 在真机上报权限
错误，故安卓不再走 WebView 相机；PC 端仍用浏览器摄像头 + jsQR。
