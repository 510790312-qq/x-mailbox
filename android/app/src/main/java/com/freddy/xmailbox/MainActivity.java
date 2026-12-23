package com.freddy.xmailbox;

import androidx.activity.ComponentActivity;
import androidx.compose.ui.platform.ComposeView;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.graphics.Color;
import android.os.Bundle;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebResourceRequest;
import android.webkit.ValueCallback;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.File;

/**
 * X邮箱 Android shell: starts the embedded Python (Flask) backend on
 * 127.0.0.1 inside the app process and shows its UI in a WebView.
 * Account data lives in the app-private files directory.
 */
public class MainActivity extends ComponentActivity {

    private WebView webView;
    private PermissionRequest pendingCameraRequest;
    private ValueCallback<Uri[]> filePathCallback;
    private static volatile int serverPort = -1;
    private static volatile String serverError = null;

    /** Clipboard bridge: navigator.clipboard is unreliable in WebView. */
    public class ClipboardBridge {
        @JavascriptInterface
        public boolean copy(String text) {
            try {
                ClipboardManager cm =
                        (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                cm.setPrimaryClip(ClipData.newPlainText("X邮箱", text));
                return true;
            } catch (Exception e) {
                return false;
            }
        }
    }

    /** Opens the downloaded update APK in the system installer. */
    public class UpdateBridge {
        @JavascriptInterface
        public boolean install(String filename) {
            try {
                String name = new File(filename).getName();
                Uri uri = Uri.parse(
                        "content://com.freddy.xmailbox.updatefiles/" + name);
                Intent intent = new Intent(Intent.ACTION_VIEW);
                intent.setDataAndType(
                        uri, "application/vnd.android.package-archive");
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                        | Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(intent);
                return true;
            } catch (Exception e) {
                return false;
            }
        }
    }

    /**
     * Native 2FA QR scanning. WebView getUserMedia failed on-device
     * with a permission error despite manifest + runtime request +
     * WebChromeClient grant, so scanning bypasses WebView media
     * entirely: request CAMERA here, open ScanActivity (Camera2 +
     * ZXing), hand the text back to the page for import.
     */
    public class ScanBridge {
        @JavascriptInterface
        public boolean start() {
            runOnUiThread(() -> {
                if (checkSelfPermission(Manifest.permission.CAMERA)
                        == PackageManager.PERMISSION_GRANTED) {
                    launchScanner();
                } else {
                    requestPermissions(
                            new String[]{Manifest.permission.CAMERA}, 2002);
                }
            });
            return true;
        }

        @JavascriptInterface
        public boolean openSettings() {
            try {
                Intent intent = new Intent(
                        Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:" + getPackageName()));
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(intent);
                return true;
            } catch (Exception e) {
                return false;
            }
        }
    }

    private void launchScanner() {
        try {
            startActivityForResult(
                    new Intent(this, ScanActivity.class), 2003);
        } catch (Exception e) {
            notifyScanError("camera-error");
        }
    }

    private void notifyScanError(String code) {
        if (webView != null) {
            webView.evaluateJavascript(
                    "window.__xmailScanError && window.__xmailScanError('"
                            + code + "')", null);
        }
    }

    /** Style sync for the native liquid-glass nav bar. */
    public class NavBridge {
        @JavascriptInterface
        public void setStyle(int alphaPercent, boolean dark,
                             String themeColorHex, boolean liquid) {
            int color = Color.rgb(0x17, 0x62, 0x4a);
            try {
                color = Color.parseColor(themeColorHex);
            } catch (Exception ignored) {
            }
            final int parsed = color;
            runOnUiThread(() ->
                    NavState.setStyle(alphaPercent, dark, parsed, liquid));
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Keep content below the status bar instead of drawing under it.
        Window window = getWindow();
        window.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS);
        window.setStatusBarColor(Color.rgb(237, 241, 238));
        window.getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.rgb(237, 241, 238));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(0, insets.getSystemWindowInsetTop(), 0,
                    insets.getSystemWindowInsetBottom());
            return insets;
        });

        webView = new WebView(this);
        webView.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setSupportZoom(true);
        settings.setBuiltInZoomControls(true);
        settings.setDisplayZoomControls(false);
        settings.setUseWideViewPort(true);
        settings.setLoadWithOverviewMode(true);
        settings.setTextZoom(100);
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String url = request.getUrl().toString();
                // External links (e.g. update download) open in the browser;
                // the local app pages stay in the WebView.
                if (!url.startsWith("http://127.0.0.1") && !url.startsWith("http://localhost")) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                    } catch (Exception ignored) {
                    }
                    return true;
                }
                return false;
            }
        });
        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(
                    WebView view,
                    ValueCallback<Uri[]> callback,
                    FileChooserParams params) {
                // Without this, <input type=file> clicks do nothing in
                // Android WebView (freddy: 从图片识别点击没反应).
                // Covers 2FA image scan and account import file alike;
                // accept types come from the page's accept attribute.
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                try {
                    Intent intent = params.createIntent();
                    startActivityForResult(intent, 2004);
                    return true;
                } catch (Exception e) {
                    filePathCallback = null;
                    callback.onReceiveValue(null);
                    return false;
                }
            }

            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                // Only camera (video capture) for 2FA QR scanning; the
                // runtime CAMERA permission is requested here, i.e. only
                // after the user taps 扫描添加, never at startup.
                boolean wantsVideo = false;
                for (String resource : request.getResources()) {
                    if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(resource)) {
                        wantsVideo = true;
                    }
                }
                if (!wantsVideo) {
                    request.deny();
                    return;
                }
                if (checkSelfPermission(Manifest.permission.CAMERA)
                        == PackageManager.PERMISSION_GRANTED) {
                    request.grant(new String[]{
                            PermissionRequest.RESOURCE_VIDEO_CAPTURE});
                } else {
                    pendingCameraRequest = request;
                    requestPermissions(
                            new String[]{Manifest.permission.CAMERA}, 2001);
                }
            }
        });
        webView.addJavascriptInterface(new ClipboardBridge(), "AndroidClipboard");
        webView.addJavascriptInterface(new UpdateBridge(), "AndroidUpdate");
        webView.addJavascriptInterface(new NavBridge(), "AndroidNav");
        webView.addJavascriptInterface(new ScanBridge(), "AndroidScan");
        ComposeView composeView = new ComposeView(this);
        composeView.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
        NavHostKt.setXMailboxContent(composeView, webView, name -> {
            webView.evaluateJavascript(
                    "window.__xmailSelectNav && window.__xmailSelectNav('"
                            + name + "')", null);
            return kotlin.Unit.INSTANCE;
        });
        root.addView(composeView);

        final TextView status = new TextView(this);
        status.setText("X邮箱启动中…");
        status.setTextSize(16);
        status.setTextColor(Color.rgb(11, 107, 79));
        status.setGravity(Gravity.CENTER);
        status.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(status);

        final ProgressBar progress = new ProgressBar(this);
        FrameLayout.LayoutParams progressParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        progressParams.gravity = Gravity.CENTER;
        progressParams.topMargin = 120;
        progress.setLayoutParams(progressParams);
        root.addView(progress);

        setContentView(root);

        final File dataDir = new File(getFilesDir(), "data");
        new Thread(() -> {
            int port = startServer(dataDir);
            runOnUiThread(() -> {
                progress.setVisibility(android.view.View.GONE);
                if (port > 0) {
                    status.setVisibility(android.view.View.GONE);
                    webView.loadUrl("http://127.0.0.1:" + port + "/");
                } else {
                    status.setText("启动失败：" + serverError
                            + "\n\n请把这个画面截图发给我。");
                    status.setTextColor(Color.rgb(176, 0, 32));
                }
            });
        }).start();
    }

    private int startServer(File dataDir) {
        if (serverPort > 0) {
            return serverPort;
        }
        synchronized (MainActivity.class) {
            if (serverPort > 0) {
                return serverPort;
            }
            try {
                if (!Python.isStarted()) {
                    Python.start(new AndroidPlatform(this));
                }
                PyObject module = Python.getInstance().getModule("android_main");
                PyObject result = module.callAttr("start", dataDir.getAbsolutePath());
                serverPort = result.toInt();
                return serverPort;
            } catch (Throwable t) {
                serverError = String.valueOf(t);
                return -1;
            }
        }
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode,
                                    Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == 2004) {
            // File chooser: always deliver (null on cancel) so the
            // page never waits forever and can open it again.
            if (filePathCallback != null) {
                Uri[] uris = WebChromeClient.FileChooserParams
                        .parseResult(resultCode, data);
                filePathCallback.onReceiveValue(uris);
                filePathCallback = null;
            }
            return;
        }
        if (requestCode != 2003) return;
        String text = data == null ? null
                : data.getStringExtra(ScanActivity.EXTRA_TEXT);
        String error = data == null ? null
                : data.getStringExtra(ScanActivity.EXTRA_ERROR);
        if (resultCode == RESULT_OK && text != null && webView != null) {
            webView.evaluateJavascript(
                    "window.__xmailScanResult && window.__xmailScanResult("
                            + org.json.JSONObject.quote(text) + ")", null);
        } else if (error != null) {
            notifyScanError(error);
        }
        // Plain cancel (back / 取消扫描） needs no page message.
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }

    @Override
    public void onRequestPermissionsResult(int requestCode,
            String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == 2002) {
            if (grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                launchScanner();
            } else {
                // No rationale after a denial = permanently denied
                // (or "don't ask again"); the page guides to settings.
                boolean permanent = !shouldShowRequestPermissionRationale(
                        Manifest.permission.CAMERA);
                notifyScanError(permanent ? "denied-permanent" : "denied");
            }
            return;
        }
        if (requestCode == 2001 && pendingCameraRequest != null) {
            if (grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                pendingCameraRequest.grant(new String[]{
                        PermissionRequest.RESOURCE_VIDEO_CAPTURE});
            } else {
                pendingCameraRequest.deny();
            }
            pendingCameraRequest = null;
        }
    }
}
