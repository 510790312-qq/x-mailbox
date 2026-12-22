package com.freddy.xmailbox

import android.graphics.Bitmap
import android.graphics.Canvas
import android.webkit.WebView
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import kotlinx.coroutines.delay
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.taocrypt.micmask.ui2.glass.FloatingBottomBar
import com.taocrypt.micmask.ui2.glass.FloatingBottomBarItem
import top.yukonga.miuix.kmp.blur.rememberLayerBackdrop
import top.yukonga.miuix.kmp.theme.ColorSchemeMode
import top.yukonga.miuix.kmp.theme.MiuixTheme
import top.yukonga.miuix.kmp.theme.ThemeController
import top.yukonga.miuix.kmp.theme.ThemePaletteStyle

/**
 * Host for MicMask's FloatingBottomBar (copied verbatim under
 * com.taocrypt.micmask.ui2.glass, GPL-3.0). The WebView page is the
 * backdrop, exactly like MicMask's own content layer.
 */
object NavState {
    var alphaPercent by mutableIntStateOf(75)
    var dark by mutableStateOf(false)
    var themeColor by mutableStateOf(Color(0xFF17624A))
    var liquid by mutableStateOf(true)
    var selected by mutableIntStateOf(0)

    @JvmStatic
    fun setStyle(alphaPercent: Int, dark: Boolean, themeColorArgb: Int,
                 liquid: Boolean) {
        this.alphaPercent = alphaPercent
        this.dark = dark
        this.themeColor = Color(themeColorArgb)
        this.liquid = liquid
    }
}

private val tabNames = listOf("all", "bound", "invalid", "mine")
private val tabLabels = listOf("全部账号", "已绑定", "令牌失效", "设置")

private fun icon(name: String, block: ImageVector.Builder.() -> Unit): ImageVector =
    ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f).apply(block).build()

private val mailIcon = icon("mail") {
    path(fill = null, stroke = androidx.compose.ui.graphics.SolidColor(Color.Black), strokeLineWidth = 1.8f) {
        moveTo(3f, 6f); horizontalLineTo(21f); verticalLineTo(18f)
        horizontalLineTo(3f); close()
        moveTo(3.5f, 7f); lineTo(12f, 13f); lineTo(20.5f, 7f)
    }
}
private val shieldIcon = icon("shield") {
    path(fill = null, stroke = androidx.compose.ui.graphics.SolidColor(Color.Black), strokeLineWidth = 1.8f) {
        moveTo(12f, 3f); lineTo(19f, 5.5f); verticalLineTo(11f)
        curveTo(19f, 16f, 16f, 19.5f, 12f, 21f)
        curveTo(8f, 19.5f, 5f, 16f, 5f, 11f)
        verticalLineTo(5.5f); close()
        moveTo(9f, 11.5f); lineTo(11.2f, 13.7f); lineTo(15.2f, 9.3f)
    }
}
private val keyIcon = icon("key") {
    path(fill = null, stroke = androidx.compose.ui.graphics.SolidColor(Color.Black), strokeLineWidth = 1.8f) {
        moveTo(14.5f, 4.5f)
        arcTo(4.5f, 4.5f, 0f, true, false, 10f, 9f)
        arcTo(4.5f, 4.5f, 0f, true, false, 14.5f, 4.5f)
        moveTo(11f, 12f); lineTo(20f, 21f)
        moveTo(16.5f, 17.5f); lineTo(19.5f, 14.5f)
    }
}
private val settingsIcon = icon("settings") {
    path(fill = null, stroke = androidx.compose.ui.graphics.SolidColor(Color.Black), strokeLineWidth = 1.8f) {
        moveTo(12f, 9f)
        arcTo(3f, 3f, 0f, true, false, 9f, 12f)
        arcTo(3f, 3f, 0f, true, false, 12f, 15f)
        arcTo(3f, 3f, 0f, true, false, 15f, 12f)
        arcTo(3f, 3f, 0f, true, false, 12f, 9f)
        moveTo(12f, 2.5f); verticalLineTo(5.5f)
        moveTo(12f, 18.5f); verticalLineTo(21.5f)
        moveTo(2.5f, 12f); horizontalLineTo(5.5f)
        moveTo(18.5f, 12f); horizontalLineTo(21.5f)
        moveTo(5.3f, 5.3f); lineTo(7.4f, 7.4f)
        moveTo(16.6f, 16.6f); lineTo(18.7f, 18.7f)
        moveTo(18.7f, 5.3f); lineTo(16.6f, 7.4f)
        moveTo(7.4f, 16.6f); lineTo(5.3f, 18.7f)
    }
}
private val tabIcons = listOf(mailIcon, shieldIcon, keyIcon, settingsIcon)

@Composable
fun XMailboxRoot(webView: WebView, onSelect: (String) -> Unit) {
    val controller = remember(NavState.dark, NavState.themeColor) {
        ThemeController(
            if (NavState.dark) ColorSchemeMode.MonetDark
            else ColorSchemeMode.MonetLight,
            keyColor = NavState.themeColor,
            paletteStyle = ThemePaletteStyle.TonalSpot,
        )
    }
    MiuixTheme(controller = controller) {
        val surface = MiuixTheme.colorScheme.surface
        // Do NOT record the WebView with layerBackdrop: capturing an
        // AndroidView into a graphics layer every frame fights the
        // WebView's hardware rendering and flashes the page white.
        // Instead the backdrop draws a throttled snapshot of the page
        // strip behind the bar, so refraction still shows content.
        var snapshot by remember { mutableStateOf<Bitmap?>(null) }
        var snapshotTop by remember { mutableIntStateOf(0) }
        LaunchedEffect(webView) {
            // PixelCopy grabs the real composited pixels;
            // webView.draw() returns blank/white under hardware
            // acceleration, which killed the edge refraction.
            val activity = webView.context as? android.app.Activity
            while (true) {
                delay(500)
                val w = webView.width
                val h = webView.height
                if (activity != null && w > 0 && h > 0) {
                    val bitmap = Bitmap.createBitmap(
                        w, h, Bitmap.Config.ARGB_8888)
                    val location = IntArray(2)
                    webView.getLocationInWindow(location)
                    val rect = android.graphics.Rect(
                        location[0], location[1],
                        location[0] + w, location[1] + h)
                    val done = kotlinx.coroutines.CompletableDeferred<Boolean>()
                    try {
                        android.view.PixelCopy.request(
                            activity.window, rect, bitmap,
                            { result ->
                                done.complete(
                                    result == android.view.PixelCopy.SUCCESS)
                            },
                            android.os.Handler(
                                android.os.Looper.getMainLooper()))
                        if (done.await()) {
                            // PixelCopy captures the whole window,
                            // including the nav bar itself; feeding
                            // that back as the backdrop created a
                            // solid grey blob hiding the icons.
                            // Erase the bar zone, filling it with
                            // the page colour sampled just above it.
                            val density = webView.resources
                                .displayMetrics.density
                            val zone = (120 * density).toInt()
                                .coerceAtMost(h)
                            val sampleY = (h - zone - 2)
                                .coerceAtLeast(0)
                            var r = 0L; var g = 0L; var b = 0L
                            var n = 0
                            var x = 0
                            while (x < w) {
                                val c = bitmap.getPixel(x, sampleY)
                                r += android.graphics.Color.red(c)
                                g += android.graphics.Color.green(c)
                                b += android.graphics.Color.blue(c)
                                n++; x += 16
                            }
                            val fill = if (n > 0) android.graphics.Color
                                .rgb((r / n).toInt(), (g / n).toInt(),
                                     (b / n).toInt())
                                else android.graphics.Color.WHITE
                            Canvas(bitmap).drawRect(
                                0f, (h - zone).toFloat(),
                                w.toFloat(), h.toFloat(),
                                android.graphics.Paint().apply {
                                    color = fill
                                })
                            snapshotTop = 0
                            snapshot = bitmap
                        }
                    } catch (e: Exception) {
                        // Keep previous snapshot.
                    }
                }
            }
        }
        val backdrop = rememberLayerBackdrop {
            drawRect(surface)
            snapshot?.let { bitmap ->
                drawImage(
                    image = bitmap.asImageBitmap(),
                    dstOffset = IntOffset(0, snapshotTop),
                    dstSize = IntSize(bitmap.width, bitmap.height),
                )
            }
        }
        Box(Modifier.fillMaxSize()) {
            AndroidView(
                factory = { webView },
                modifier = Modifier.fillMaxSize(),
            )
            FloatingBottomBar(
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .navigationBarsPadding()
                    // Extra clearance + no clipping: the press
                    // magnification scales the bar/indicator beyond
                    // its layout bounds and was cut off at the
                    // bottom screen edge.
                    .padding(bottom = 20.dp)
                    .graphicsLayer {
                        clip = false
                        alpha = 0.45f + 0.55f *
                            ((NavState.alphaPercent - 30) / 70f)
                                .coerceIn(0f, 1f)
                    }
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                    ) {},
                selectedIndex = { NavState.selected },
                onSelected = { i ->
                    NavState.selected = i
                    onSelect(tabNames[i])
                },
                backdrop = backdrop,
                onReselect = { onSelect(tabNames[NavState.selected]) },
                tabsCount = tabNames.size,
                isBlurEnabled = NavState.liquid,
                isGaussianBlurEnabled = !NavState.liquid,
            ) {
                tabLabels.forEachIndexed { i, label ->
                    FloatingBottomBarItem(
                        onClick = {
                            NavState.selected = i
                            onSelect(tabNames[i])
                        },
                        modifier = Modifier.defaultMinSize(minWidth = 72.dp),
                    ) {
                        val itemColor = if (i == NavState.selected)
                            NavState.themeColor
                        else if (NavState.dark) Color(0xFFF2F5F3) else Color(0xFF44524B)
                        Icon(
                            tabIcons[i], label,
                            tint = itemColor,
                        )
                        Text(
                            label, fontSize = 11.sp, lineHeight = 14.sp,
                            color = itemColor,
                            maxLines = 1, softWrap = false,
                            overflow = TextOverflow.Visible,
                        )
                    }
                }
            }
        }
    }
}

/** Java-friendly entry point (MainActivity is Java). */
fun androidx.compose.ui.platform.ComposeView.setXMailboxContent(
    webView: WebView,
    onSelect: (String) -> Unit,
) {
    setContent { XMailboxRoot(webView, onSelect) }
}
