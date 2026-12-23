package com.freddy.xmailbox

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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInParent
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.IntOffset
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

/**
 * Middle tint alpha under the bar for the settings
 * transparency slider (30..100, default 75), per freddy's
 * design (2026-12-23): 「就导航背景外描边跟水滴玻璃一样有
 * 折射就可以了中间就是透的」-- the capsule middle is
 * transparent, only the outer rim carries the glass edge.
 * Slider full (100) = middle fully clear, no host tint;
 * slider low (30) = a light solid backing (0.28) for
 * readability; default 75 keeps just 0.10 so page text under
 * the bar stays clearly visible through the component's own
 * 0.4-alpha dark container. Never a grey block again.
 */
internal fun navMiddleTintAlpha(alphaPercent: Int): Float =
    ((100 - alphaPercent.coerceIn(30, 100)) / 70f) * 0.28f

/** Rim strength follows the slider: fuller = clearer glass edge. */
internal fun navRimAlpha(alphaPercent: Int): Float =
    0.55f + 0.45f * ((alphaPercent.coerceIn(30, 100) - 30) / 70f)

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
        // Transparent middle + glass rim (1.6.25), freddy's
        // design: 「就导航背景外描边跟水滴玻璃一样有折射就
        // 可以了中间就是透的」. Every snapshot-faking
        // iteration failed on his phone differently --
        // mirroring put reversed ghost text in the capsule
        // (1.6.22/1.6.23), edge-extending a single row through
        // the zone under the bar made a solid grey block with
        // nothing visible underneath (1.6.24), whole-window
        // PixelCopy fed the bar back into itself
        // (1.6.13/1.6.14), recording the WebView per frame
        // flickered the page (1.6.9). All snapshot code is
        // deleted; nothing captures the page, so no flicker,
        // no lag, no fake refracted text.
        //
        // The backdrop layer records NOTHING (fully
        // transparent), so the component samples transparency
        // and paints only its own 0.4-alpha dark container;
        // the real WebView page behind the overlay shows
        // through the capsule middle directly. The glass look
        // comes from the rim drawn over the capsule edge below
        // (bright top specular edge, fainter sides, light
        // bottom edge, inner line -- the liquid-glass rim),
        // plus the component's own highlight and droplet lens.
        // The transparency slider controls the faint middle
        // tint under the bar and the rim strength.
        //
        // The empty alpha(0) layerBackdrop box below is still
        // required: without a recorded layer node the component
        // has no layer coordinates and samples an uninitialized
        // region (solid black, seen in 1.6.20 development).
        val backdrop = rememberLayerBackdrop {
            drawContent()
        }
        var barOffset by remember { mutableStateOf(Offset.Zero) }
        var barSize by remember { mutableStateOf(Size.Zero) }
        // No statusBarsPadding here: MainActivity's root View
        // already pads for the status bar, so adding it again in
        // Compose double-counted the inset and left a large blank
        // band above the hero poster (freddy, 2026-12-23).
        Box(Modifier.fillMaxSize()) {
            // Empty recorded layer for the backdrop (see
            // above). alpha(0), behind the WebView, no content:
            // gives the solid backdrop layer its coordinates.
            Box(
                Modifier
                    .fillMaxSize()
                    .alpha(0f)
                    .layerBackdrop(backdrop),
            )
            AndroidView(
                factory = { webView },
                modifier = Modifier.fillMaxSize(),
            )
            // Faint middle tint under the bar footprint
            // (slider-controlled, see navMiddleTintAlpha).
            // Above the WebView, below the bar; no pointer
            // input so touches pass through outside the bar.
            Canvas(Modifier.fillMaxSize()) {
                if (barSize.width > 0f && barSize.height > 0f) {
                    drawRoundRect(
                        color = Color.Black,
                        topLeft = barOffset,
                        size = barSize,
                        cornerRadius = CornerRadius(
                            barSize.height / 2f, barSize.height / 2f),
                        alpha = navMiddleTintAlpha(
                            NavState.alphaPercent),
                    )
                }
            }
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
            // the page like in MicMask. Transparency slider
            // drives the middle tint + rim strength (above /
            // below), visibly changing how transparent the
            // capsule middle is without touching the bar's
            // drawing bounds.
            // MicMask glass files unchanged.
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
                        // and text shadow below: the capsule
                        // middle is transparent now, so white
                        // labels need this to stay readable over
                        // a white page without a grey backing.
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
            // Glass rim over the capsule edge: bright specular
            // top edge, faint sides, light bottom edge, plus a
            // fainter inner line -- the liquid-glass rim freddy
            // asked for, while the middle stays transparent.
            // Drawn over the bar's perimeter only (icons/labels
            // are inset, untouched); no pointer input.
            Canvas(Modifier.fillMaxSize()) {
                if (barSize.width > 0f && barSize.height > 0f) {
                    val rim = navRimAlpha(NavState.alphaPercent)
                    val radius = barSize.height / 2f
                    val strokePx = 1.6f * density
                    // Soft drop shadow under the capsule.
                    drawRoundRect(
                        color = Color.Black,
                        topLeft = barOffset + Offset(0f, 3f * density),
                        size = barSize,
                        cornerRadius = CornerRadius(radius, radius),
                        alpha = 0.16f,
                        style = Stroke(width = 3f * density),
                    )
                    // Outer rim: vertical light gradient.
                    drawRoundRect(
                        brush = Brush.verticalGradient(
                            colors = listOf(
                                Color.White.copy(alpha = 0.95f * rim),
                                Color.White.copy(alpha = 0.35f * rim),
                                Color.White.copy(alpha = 0.18f * rim),
                                Color.White.copy(alpha = 0.55f * rim),
                            ),
                            startY = barOffset.y,
                            endY = barOffset.y + barSize.height,
                        ),
                        topLeft = barOffset,
                        size = barSize,
                        cornerRadius = CornerRadius(radius, radius),
                        style = Stroke(width = strokePx),
                    )
                    // Inner rim line, fainter, for glass depth.
                    val inset = strokePx * 1.4f
                    drawRoundRect(
                        brush = Brush.verticalGradient(
                            colors = listOf(
                                Color.White.copy(alpha = 0.40f * rim),
                                Color.Transparent,
                                Color.Black.copy(alpha = 0.18f * rim),
                            ),
                            startY = barOffset.y,
                            endY = barOffset.y + barSize.height,
                        ),
                        topLeft = barOffset + Offset(inset, inset),
                        size = Size(
                            barSize.width - inset * 2,
                            barSize.height - inset * 2),
                        cornerRadius = CornerRadius(
                            radius - inset, radius - inset),
                        style = Stroke(width = strokePx * 0.7f),
                    )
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
