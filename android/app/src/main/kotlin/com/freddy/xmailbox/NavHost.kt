package com.freddy.xmailbox

import android.graphics.Bitmap
import android.graphics.Canvas
import android.webkit.WebView
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInParent
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.taocrypt.micmask.ui2.glass.FloatingBottomBar
import com.taocrypt.micmask.ui2.glass.FloatingBottomBarItem
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.delay
import top.yukonga.miuix.kmp.blur.layerBackdrop
import top.yukonga.miuix.kmp.blur.rememberLayerBackdrop
import top.yukonga.miuix.kmp.theme.MiuixTheme
import top.yukonga.miuix.kmp.theme.darkColorScheme

/**
 * Host for MicMask's FloatingBottomBar (copied verbatim under
 * com.taocrypt.micmask.ui2.glass, GPL-3.0). Capsule and droplet
 * glass are MicMask's, unmodified (freddy, 2026-12-24:
 * 「按安卓 1.6.25这个版本改。我只要导航栏改。不要改水滴玻璃」
 * and 「不是外描边。是边缘改成水滴玻璃的折射」). The host
 * only feeds the component's backdrop with the real page
 * content under the bar so its own lens shader refracts at
 * the capsule edge while the middle stays see-through.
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

/**
 * Backdrop content alpha for the settings transparency
 * slider (30..100, default 75): fuller slider = page content
 * under the capsule shows through clearer; lower = content
 * fades toward the page background colour (more solid bar).
 */
internal fun navBackdropAlpha(alphaPercent: Int): Float =
    0.45f + 0.55f * ((alphaPercent.coerceIn(30, 100) - 30) / 70f)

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
    // Host theme only: primary = freddy's theme colour (droplet
    // accent / selected tab), background dark so the component
    // keeps its dark-glass choices, surfaceContainer a dark
    // neutral -- the component paints it at 0.4 alpha over the
    // backdrop content, the MicMask dark-glass tint. The
    // capsule middle is see-through because the backdrop is
    // the real page (below), not an empty layer: feeding an
    // empty transparent backdrop made the shader render the
    // capsule solid black (1.6.25), and a host-drawn rim line
    // is not what freddy asked for -- the edge refraction must
    // come from the component's own lens shader bending the
    // content under the capsule edge.
    val colors = remember(NavState.themeColor) {
        darkColorScheme(
            primary = NavState.themeColor,
            background = Color(0xFF121212),
            surfaceContainer = Color(0xFF1C1C1E),
        )
    }
    MiuixTheme(colors = colors) {
        var barOffset by remember { mutableStateOf(Offset.Zero) }
        var barSize by remember { mutableStateOf(Size.Zero) }
        // Real page content under the bar, fed to the component
        // as its backdrop. MicMask's native hosting records the
        // whole content layer (1.6.9, whose liquid-glass look
        // freddy approved), but recording the WebView every
        // frame flickered the whole page. Host-side compromise:
        // Draw only the strip under the capsule (plus
        // 48dp around it for the lens to sample), only when the
        // page scrolled or every ~0.7s, double-buffered so the
        // bitmap on screen is never mutated in place. The page
        // itself is never recorded, so no flicker/lag; the
        // component lens refracts this real content at the
        // capsule edge and the middle shows it through.
        var backdropBitmap by remember { mutableStateOf<ImageBitmap?>(null) }
        var backdropOffset by remember { mutableStateOf(IntOffset.Zero) }
        var backdropDrawSize by remember { mutableStateOf(IntSize.Zero) }
        val buffers = remember { arrayOfNulls<Bitmap>(2) }
        var bufferIndex by remember { mutableIntStateOf(0) }
        val pageDirty = remember { AtomicBoolean(true) }
        val density = LocalDensity.current
        val backdrop = rememberLayerBackdrop { drawContent() }
        LaunchedEffect(Unit) {
            var lastCapture = 0L
            while (true) {
                delay(90)
                val now = System.currentTimeMillis()
                if (barSize.width <= 0f || webView.width <= 0) continue
                if (!pageDirty.get() && backdropBitmap != null &&
                    now - lastCapture < 700) continue
                pageDirty.set(false)
                lastCapture = now
                val pad = with(density) { 48.dp.roundToPx() }
                val left = (barOffset.x.toInt() - pad).coerceAtLeast(0)
                val top = (barOffset.y.toInt() - pad).coerceAtLeast(0)
                val right = (barOffset.x.toInt() +
                    barSize.width.toInt() + pad).coerceAtMost(webView.width)
                val bottom = (barOffset.y.toInt() +
                    barSize.height.toInt() + pad).coerceAtMost(webView.height)
                if (right <= left || bottom <= top) continue
                bufferIndex = 1 - bufferIndex
                var bmp = buffers[bufferIndex]
                if (bmp == null || bmp.width != right - left ||
                    bmp.height != bottom - top) {
                    bmp = Bitmap.createBitmap(
                        right - left, bottom - top,
                        Bitmap.Config.ARGB_8888)
                    buffers[bufferIndex] = bmp
                }
                // webView.draw into a strip-sized canvas (the
                // capture route that worked on freddy's phone in
                // 1.6.10; PixelCopy has no View overload and a
                // Window capture would include the capsule
                // itself). Synchronous but strip-only and
                // throttled above; double-buffered swap.
                val canvas = Canvas(bmp)
                canvas.translate(-left.toFloat(), -top.toFloat())
                webView.draw(canvas)
                backdropOffset = IntOffset(left, top)
                backdropDrawSize = IntSize(right - left, bottom - top)
                backdropBitmap = bmp.asImageBitmap()
            }
        }
        // No statusBarsPadding here: MainActivity's root View
        // already pads for the status bar, so adding it again in
        // Compose double-counted the inset and left a large blank
        // band above the hero poster (freddy, 2026-12-23).
        Box(Modifier.fillMaxSize()) {
            // Backdrop layer: page background colour (so the
            // shader never samples transparency into black
            // before the first capture) plus the captured strip
            // at its real position, aligned 1:1 with the page.
            // Behind the WebView; only the component samples it.
            Box(
                Modifier
                    .fillMaxSize()
                    .layerBackdrop(backdrop),
            ) {
                Canvas(Modifier.fillMaxSize()) {
                    drawRect(
                        if (NavState.dark) Color(0xFF111111)
                        else Color.White)
                    backdropBitmap?.let { image ->
                        drawImage(
                            image,
                            dstOffset = backdropOffset,
                            dstSize = backdropDrawSize,
                            alpha = navBackdropAlpha(
                                NavState.alphaPercent),
                        )
                    }
                }
            }
            AndroidView(
                factory = {
                    webView.setOnScrollChangeListener { _, _, _, _, _ ->
                        pageDirty.set(true)
                    }
                    webView
                },
                modifier = Modifier.fillMaxSize(),
            )
            // Hosted exactly the way MicMask hosts it:
            // BottomCenter + navigationBarsPadding + 12dp bottom,
            // no graphicsLayer/stage around the bar (an alpha
            // offscreen layer clipped the press magnification
            // at the bar bounds, 1.6.11-1.6.19). Capsule,
            // droplet, lens refraction are the component's.
            FloatingBottomBar(
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .navigationBarsPadding()
                    .padding(bottom = 12.dp)
                    .onGloballyPositioned { coords ->
                        val pos = coords.positionInParent()
                        val size = Size(
                            coords.size.width.toFloat(),
                            coords.size.height.toFloat())
                        if (size != barSize ||
                            (pos - barOffset).getDistance() > 0.5f) {
                            barOffset = pos
                            barSize = size
                            pageDirty.set(true)
                        }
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
                        modifier = Modifier.defaultMinSize(minWidth = 54.dp),
                    ) {
                        val itemColor = if (i == NavState.selected)
                            NavState.themeColor
                        else Color.White
                        // Soft dark shadow copy behind the icon
                        // and text shadow below: white labels stay
                        // readable over light page content showing
                        // through the capsule middle.
                        Box(contentAlignment = Alignment.Center) {
                            Icon(
                                tabIcons[i], null,
                                tint = Color.Black.copy(alpha = 0.35f),
                                modifier = Modifier.offset {
                                    IntOffset(0, 2)
                                },
                            )
                            Icon(
                                tabIcons[i], label,
                                tint = itemColor,
                            )
                        }
                        Text(
                            label, fontSize = 11.sp, lineHeight = 14.sp,
                            color = itemColor,
                            style = TextStyle(
                                shadow = Shadow(
                                    color = Color.Black.copy(
                                        alpha = 0.45f),
                                    offset = Offset(0f, 1.5f),
                                    blurRadius = 3f,
                                ),
                            ),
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
