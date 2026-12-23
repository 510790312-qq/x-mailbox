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

private val tabNames = listOf("all", "bound", "invalid", "2fa", "sms", "mine")
private val tabLabels = listOf("全部账号", "已绑定", "令牌失效", "2FA", "接码", "设置")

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
private val smsIcon = icon("sms") {
    path(fill = null, stroke = androidx.compose.ui.graphics.SolidColor(Color.Black), strokeLineWidth = 1.8f) {
        moveTo(4f, 5f); horizontalLineTo(20f); verticalLineTo(16f)
        horizontalLineTo(9f); lineTo(4f, 20f); close()
        moveTo(8f, 9f); horizontalLineTo(16f)
        moveTo(8f, 12.5f); horizontalLineTo(13f)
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
private val tabIcons = listOf(mailIcon, shieldIcon, keyIcon, lockIcon, smsIcon, settingsIcon)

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
        var snapshotHeight by remember { mutableIntStateOf(0) }
        var snapshotTick by remember { mutableIntStateOf(0) }
        LaunchedEffect(webView) {
            // PixelCopy grabs the real composited pixels;
            // webView.draw() returns blank/white under hardware
            // acceleration, which killed the edge refraction.
            //
            // Performance (freddy 2026-12-23: text seen through the
            // nav glass stuttered while scrolling): the old code
            // PixelCopied the WHOLE window into a fresh full-size
            // Bitmap every 500ms, so the refracted text updated at
            // 2fps in jumps and each capture moved ~8MB. Now only
            // the 180dp strip behind/above the bar is captured
            // (~5x fewer pixels), the Bitmap is reused, captures
            // run every ~80ms while the page is actually scrolling
            // (scrollY changed) so the glass text follows smoothly,
            // and idle pages are captured at most every 1.5s.
            val activity = webView.context as? android.app.Activity
            var lastScrollY = Int.MIN_VALUE
            var lastCaptureAt = 0L
            // Ping-pong buffers: never mutate the bitmap that is
            // currently on screen. The old code PixelCopied into
            // the displayed bitmap in place and then mirrored 120
            // rows over it on the main thread every ~80ms while
            // scrolling, so the glass showed torn half-old/half-new
            // frames -- the flicker and ghost text freddy reported
            // (2026-12-23: 透视不对 / 滑动一闪一闪). Capture into
            // the spare, publish it in one state swap, and reuse
            // the previously displayed bitmap as the next spare.
            var spare: Bitmap? = null
            while (true) {
                delay(50)
                val w = webView.width
                val h = webView.height
                if (activity == null || w <= 0 || h <= 0) continue
                val now = System.currentTimeMillis()
                val scrolling = webView.scrollY != lastScrollY
                if (!scrolling && snapshot != null &&
                    now - lastCaptureAt < 1500) continue
                if (now - lastCaptureAt < 80) continue
                lastScrollY = webView.scrollY
                lastCaptureAt = now
                val density = webView.resources.displayMetrics.density
                val stripH = (160 * density).toInt().coerceAtMost(h)
                val existing = spare
                val bitmap = if (existing != null &&
                    existing.width == w && existing.height == stripH) {
                    existing
                } else {
                    Bitmap.createBitmap(w, stripH, Bitmap.Config.ARGB_8888)
                }
                spare = null
                val location = IntArray(2)
                webView.getLocationInWindow(location)
                val rect = android.graphics.Rect(
                    location[0], location[1] + h - stripH,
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
                        // The strip includes the nav bar itself;
                        // its pixels must not feed back into the
                        // glass. The old code MIRRORED the page
                        // rows above the bar into the bar zone,
                        // which put reversed, offset ghost text
                        // inside the capsule (freddy: 透视不对 --
                        // 错位重影, grey opaque block). Instead
                        // edge-clamp: stretch the single page row
                        // just above the bar footprint (64dp bar
                        // + 12dp margin + inset slack = 96dp)
                        // down through the zone. Columns stay
                        // aligned with the real page, no fake text
                        // appears, and the refraction at the bar's
                        // top edge still samples real, correctly
                        // positioned rows above the zone. One
                        // stretched draw replaces 120 getPixels/
                        // setPixels row copies on the main thread.
                        val zone = (96 * density).toInt()
                            .coerceAtMost(stripH / 2)
                        val srcY = stripH - zone - 1
                        if (srcY >= 0) {
                            val paint = android.graphics.Paint(
                                android.graphics.Paint.FILTER_BITMAP_FLAG)
                            android.graphics.Canvas(bitmap).drawBitmap(
                                bitmap,
                                android.graphics.Rect(0, srcY, w, srcY + 1),
                                android.graphics.Rect(
                                    0, stripH - zone, w, stripH),
                                paint)
                        }
                        snapshotTop = h - stripH
                        snapshotHeight = stripH
                        // Atomic publish: new frame ready first,
                        // old displayed bitmap becomes the spare.
                        spare = snapshot
                        snapshot = bitmap
                        snapshotTick++
                    } else {
                        spare = bitmap
                    }
                } catch (e: Exception) {
                    // Keep previous snapshot; recycle the spare.
                    if (spare == null) spare = bitmap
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
        // Higher floor than before (was 0.1 + 0.75*frac, ~0.58 at
        // the 75% default): snapshot over the dark surface at 58%
        // turned the white page into a grey opaque block. At
        // ~0.72 default the page shows through the glass while
        // the component's own dark container tint keeps the
        // white labels readable; slider still spans 0.30..0.95.
        val snapshotAlpha = 0.3f + 0.65f *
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
            // zone is edge-clamped from the row above the bar, so
            // it contains no nav bar and no mirrored ghost text.
            Box(
                Modifier
                    .fillMaxSize()
                    .alpha(0f)
                    .layerBackdrop(backdrop),
            ) {
                Canvas(Modifier.fillMaxSize()) {
                    @Suppress("UNUSED_EXPRESSION") snapshotTick
                    snapshot?.let { bitmap ->
                        drawImage(
                            image = bitmap.asImageBitmap(),
                            dstOffset = IntOffset(0, snapshotTop),
                            dstSize = IntSize(
                                size.width.toInt(),
                                snapshotHeight,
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
                        modifier = Modifier.defaultMinSize(minWidth = 54.dp),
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
