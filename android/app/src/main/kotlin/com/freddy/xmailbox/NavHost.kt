package com.freddy.xmailbox

import android.graphics.Bitmap
import android.graphics.Canvas
import android.webkit.WebView
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.requiredHeight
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
            // Always dark glass: tab content is white by default
            // (selected = theme colour), readable on dark glass.
            ColorSchemeMode.MonetDark,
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
                            // including the nav bar itself. The
                            // backdrop is drawn over the bar content,
                            // so an opaque snapshot (1.6.13/1.6.14
                            // filled the bar zone with a solid
                            // sampled grey) buried the icons/labels
                            // under a grey capsule. Mirror the page
                            // rows just above the bar into the bar
                            // zone instead, so the backdrop looks
                            // like the page behind the glass, and
                            // draw it semi-transparent below.
                            val density = webView.resources
                                .displayMetrics.density
                            val zone = (120 * density).toInt()
                                .coerceAtMost(h / 2)
                            val row = IntArray(w)
                            for (i in 0 until zone) {
                                val srcY = h - zone - 1 - i
                                if (srcY < 0) break
                                bitmap.getPixels(row, 0, w, 0, srcY, w, 1)
                                bitmap.setPixels(
                                    row, 0, w, 0, h - zone + i, w, 1)
                            }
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
            // Backdrop must be the real page, like MicMask's own
            // content layer. The previous opaque dark surface rect
            // plus an 18%-alpha snapshot made the whole bar solid
            // black and the pressed droplet's background broke up
            // (freddy, 2026-12-23). The snapshot's bar zone is
            // mirrored from the page above, so it contains no nav
            // bar and cannot grey the icons out; the component's
            // own translucent container colour darkens it enough
            // for the white tab content.
            if (snapshot == null) drawRect(surface)
            snapshot?.let { bitmap ->
                drawImage(
                    image = bitmap.asImageBitmap(),
                    dstOffset = IntOffset(0, snapshotTop),
                    dstSize = IntSize(bitmap.width, bitmap.height),
                    alpha = 1f,
                )
            }
        }
        // No statusBarsPadding here: MainActivity's root View
        // already pads for the status bar, so adding it again in
        // Compose double-counted the inset and left a large blank
        // band above the hero poster (freddy, 2026-12-23).
        Box(Modifier.fillMaxSize()) {
            AndroidView(
                factory = { webView },
                modifier = Modifier.fillMaxSize(),
            )
            // Larger drawing area for the bar: the selected capsule
            // (56dp tall) magnifies to 78/56 = 1.39x on press, and
            // the drag-velocity factors in the component push it to
            // ~1.74x wide / ~1.67x tall (~125x94dp), overflowing the
            // component's own 64dp bounds by up to ~15dp top/bottom
            // and ~27dp at the edge tabs.
            //
            // 1.6.16/1.6.17 still clipped it: the stage was
            // height(128.dp) THEN navigationBarsPadding(), so the
            // nav-bar inset was subtracted from inside the 128dp.
            // The bar needs 24+64+24 = 112dp, so any inset over
            // 16dp coerced the component below its 64dp design
            // height (56dp at a 24dp inset, 32dp at 48dp), squashing
            // the bar and flattening the pressed droplet.
            //
            // Fix, host layer only: navigationBarsPadding() goes
            // OUTSIDE the stage height so the inset adds below the
            // stage instead of eating it, the stage is a
            // requiredHeight(192.dp) that can never be coerced
            // shorter, and the bar carries enough padding (48 top /
            // 32 sides / 24 bottom) that even the worst-case
            // velocity-magnified droplet stays inside the bar's own
            // measured bounds on all four sides. Bottom padding and
            // bottom alignment are unchanged, so the bar sits at
            // exactly the same height as before. MicMask glass
            // files unchanged.
            Box(
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .requiredHeight(192.dp)
                    .graphicsLayer { clip = false },
                contentAlignment = Alignment.BottomCenter,
            ) {
            FloatingBottomBar(
                modifier = Modifier
                    .padding(horizontal = 40.dp)
                    .padding(top = 48.dp, bottom = 24.dp)
                    .graphicsLayer {
                        clip = false
                        // Floor at 0.8: this alpha applies to the
                        // whole bar including icons/labels, and a
                        // low slider value washed them out.
                        alpha = 0.8f + 0.2f *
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
                        else Color.White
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
}

/** Java-friendly entry point (MainActivity is Java). */
fun androidx.compose.ui.platform.ComposeView.setXMailboxContent(
    webView: WebView,
    onSelect: (String) -> Unit,
) {
    setContent { XMailboxRoot(webView, onSelect) }
}
