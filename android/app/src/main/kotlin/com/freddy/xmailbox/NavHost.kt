package com.freddy.xmailbox

import android.graphics.Bitmap
import android.webkit.WebView
import androidx.compose.foundation.Canvas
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
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.taocrypt.micmask.ui2.glass.FloatingBottomBar
import com.taocrypt.micmask.ui2.glass.FloatingBottomBarItem
import top.yukonga.miuix.kmp.blur.layerBackdrop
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

private val tabNames = listOf("all", "bound", "invalid", "2fa", "mine")
private val tabLabels = listOf("全部账号", "已绑定", "令牌失效", "2FA", "设置")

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
private val lockIcon = icon("lock") {
    path(fill = null, stroke = androidx.compose.ui.graphics.SolidColor(Color.Black), strokeLineWidth = 1.8f) {
        moveTo(5f, 10f); horizontalLineTo(19f); verticalLineTo(20f)
        horizontalLineTo(5f); close()
        moveTo(8f, 10f); verticalLineTo(7f)
        arcTo(4f, 4f, 0f, true, true, 16f, 7f)
        verticalLineTo(10f)
        moveTo(12f, 13.5f)
        arcTo(1.6f, 1.6f, 0f, true, false, 10.4f, 15f)
        arcTo(1.6f, 1.6f, 0f, true, false, 12f, 13.5f)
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
private val tabIcons = listOf(mailIcon, shieldIcon, keyIcon, lockIcon, settingsIcon)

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
        // Backdrop hosted the MicMask way: rememberLayerBackdrop
        // records a full-size layer (the alpha(0) snapshot box
        // below, via Modifier.layerBackdrop) and drawContent()
        // replays it, so drawBackdrop samples the page at the
        // bar's real coordinates. The previous version drew the
        // full-window bitmap inside rememberLayerBackdrop with no
        // layerBackdrop node, so there were no layer coordinates
        // and the bar sampled the wrong region (solid black).
        // The transparency slider now drives the snapshot alpha
        // over the dark surface instead of a graphicsLayer alpha
        // on the bar (see below why that clipped the droplet).
        val backdrop = rememberLayerBackdrop {
            drawRect(surface)
            drawContent()
        }
        val snapshotAlpha = 0.1f + 0.75f *
            ((NavState.alphaPercent - 30) / 70f).coerceIn(0f, 1f)
        // No statusBarsPadding here: MainActivity's root View
        // already pads for the status bar, so adding it again in
        // Compose double-counted the inset and left a large blank
        // band above the hero poster (freddy, 2026-12-23).
        Box(Modifier.fillMaxSize()) {
            // Full-size snapshot layer for the backdrop, recorded
            // via Modifier.layerBackdrop exactly like MicMask
            // records its page content. alpha(0) so it never
            // covers the WebView (same trick the component uses
            // for its tabs backdrop); placed behind the WebView
            // so it cannot intercept touches. The snapshot's bar
            // zone is mirrored from above, so it contains no nav
            // bar and cannot grey the icons out.
            Box(
                Modifier
                    .fillMaxSize()
                    .alpha(0f)
                    .layerBackdrop(backdrop),
            ) {
                Canvas(Modifier.fillMaxSize()) {
                    snapshot?.let { bitmap ->
                        drawImage(
                            image = bitmap.asImageBitmap(),
                            dstOffset = IntOffset(0, snapshotTop),
                            dstSize = IntSize(
                                size.width.toInt(),
                                size.height.toInt(),
                            ),
                            alpha = snapshotAlpha,
                        )
                    }
                }
            }
            AndroidView(
                factory = { webView },
                modifier = Modifier.fillMaxSize(),
            )
            // Hosted exactly the way MicMask hosts it (and the
            // way 1.6.9 did, the version freddy approved):
            // BottomCenter + navigationBarsPadding + 12dp bottom.
            //
            // Why the pressed droplet kept clipping on
            // 1.6.11-1.6.19 despite ever-larger stage/padding:
            // the host wrapped the bar in
            // Modifier.graphicsLayer { alpha = ... } for the
            // transparency slider. An alpha graphics layer is an
            // offscreen buffer sized exactly to the bar, so the
            // press magnification (droplet 1.39x, bar itself
            // scaling up) was cut off at the bar's own bounds on
            // all four sides -- left droplet edge and right bar
            // end truncated in freddy's 1.6.19 screenshot -- no
            // matter how much padding surrounded it, because the
            // padding was outside the layer. clip=false cannot
            // help: drawing outside an offscreen buffer has
            // nowhere to land.
            //
            // Fix, host layer only: no graphicsLayer and no
            // stage/padding around the bar at all, so the
            // magnified droplet and scaled bar draw freely over
            // the page like in MicMask. Transparency slider now
            // drives the backdrop snapshot alpha (above), which
            // visibly changes how much page shows through the
            // glass without touching the bar's drawing bounds.
            // MicMask glass files unchanged.
            FloatingBottomBar(
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .navigationBarsPadding()
                    .padding(bottom = 12.dp)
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
                        modifier = Modifier.defaultMinSize(minWidth = 62.dp),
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

/** Java-friendly entry point (MainActivity is Java). */
fun androidx.compose.ui.platform.ComposeView.setXMailboxContent(
    webView: WebView,
    onSelect: (String) -> Unit,
) {
    setContent { XMailboxRoot(webView, onSelect) }
}
