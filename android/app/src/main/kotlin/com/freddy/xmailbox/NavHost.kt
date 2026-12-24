package com.freddy.xmailbox

import android.webkit.WebView
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.sizeIn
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
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.freddy.xmailbox.glass.FloatingBottomBar
import com.freddy.xmailbox.glass.FloatingBottomBarItem
import com.kyant.backdrop.backdrops.layerBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop

/**
 * Bottom nav hosted the way freddy's bodle-voice (X配音)
 * v1.1.13 hosts it, at his request (2026-12-24:
 * 「参考一下这个项目的导航栏」): the glass
 * FloatingBottomBar from that project (see glass/
 * package), hosted at the bottom the same way. Its
 * backdrop feeding differs for the WebView page; see
 * the 1.6.30/1.6.31 notes below.
 * Adaptations for X邮箱 only: six tabs, white default /
 * theme-colour selected labels (freddy's colour spec; the
 * capsule stays dark glass in both modes so white labels
 * read), and the settings transparency slider mapped
 * through bodle-voice's alphaFromTransparency formula.
 *
 * 1.6.30 flicker fix removed the WebView from the
 * recorded layer but fed the capsule a strip bitmap
 * captured every 0.5s; drawBackdrop paints sampled
 * pixels opaquely inside the capsule, so a stale or
 * blank strip (webView.draw under hardware
 * acceleration) read as an opaque patch that never
 * matched the live page scrolling underneath
 * (freddy: 「现在不闪了背景又不透了」).
 *
 * 1.6.31: no sampled backdrop at all. The capsule
 * gets a transparent backdrop layer: its lens shader returns
 * content.eval(coord) in the middle (alpha preserved)
 * and vibrancy is a saturation-only colour matrix
 * with no offset, so sampling transparency stays
 * transparent (verified in backdrop-1.0.0 bytecode;
 * unlike the old MicMask shader it does not render
 * black). The only fill inside the capsule is the
 * component's own containerColor at the slider's
 * containerAlpha (0.25 at the default 75), so the
 * live page underneath shows through for real,
 * aligned 1:1 while scrolling, with no capture and
 * therefore no flicker. Trade-off: the rim lens now
 * refracts transparency, so edge refraction of the
 * text itself is gone; the glass highlight rim,
 * droplet magnification/slide and all bodle-voice
 * parameters are unchanged from approved 1.6.29.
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
private val tabLabels = listOf("账号", "已绑定", "失效", "2FA", "接码", "设置")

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
    // Transparent backdrop layer: records an empty Box
    // (nothing drawn, no seed colour, no strip), so the
    // capsule samples transparency and its middle is
    // only the container tint at the slider alpha; the
    // live WebView underneath shows through it directly
    // (see header comment). Recording an empty Compose
    // box cannot flicker the WebView.
    val backdrop = rememberLayerBackdrop()
    // No statusBarsPadding here: MainActivity's root View
    // already pads for the status bar; adding it again in
    // Compose double-counted the inset (blank band above
    // the hero poster, 2026-12-23).
    Box(Modifier.fillMaxSize()) {
        Box(Modifier.fillMaxSize().layerBackdrop(backdrop))
        AndroidView(
            factory = { webView },
            modifier = Modifier.fillMaxSize(),
        )
        FloatingBottomBar(
            // Wider capsule (freddy, 2026-12-25: 「导航栏宽度再大
            // 一些」): was intrinsic width (6 x 54dp min + padding
            // = ~332dp, centred, so margins grew on wider phones);
            // now full width with 12dp side margins. 12dp still
            // leaves room for the press magnification (capsule
            // scales ~1.05, edge droplet 78/56) without clipping
            // at the screen edge.
            modifier = Modifier.align(Alignment.BottomCenter)
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(start = 12.dp, end = 12.dp, bottom = 12.dp)
                .clickable(remember { MutableInteractionSource() }, null) {},
            selectedIndex = { NavState.selected },
            onSelected = { i ->
                NavState.selected = i
                onSelect(tabNames[i])
            },
            backdrop = backdrop,
            onReselect = { onSelect(tabNames[NavState.selected]) },
            tabsCount = tabNames.size,
            // Dark-glass capsule in both modes (freddy's
            // screenshots + white-label spec); bodle-voice
            // passes its card colour, dark #17171A.
            isDarkTheme = true,
            accent = NavState.themeColor,
            surfaceContainer = Color(0xFF17171A),
            isBlurEnabled = NavState.liquid,
            // bodle-voice alphaFromTransparency(pct):
            // (1 - pct/100) coerced to 0.05..0.95, so the
            // settings slider at 75 gives containerAlpha
            // 0.25 and fuller slider = clearer capsule.
            containerAlpha = (1f - NavState.alphaPercent / 100f)
                .coerceIn(0.05f, 0.95f),
            isGaussianBlurEnabled = true,
        ) {
            tabLabels.forEachIndexed { i, label ->
                FloatingBottomBarItem(
                    onClick = {
                        NavState.selected = i
                        onSelect(tabNames[i])
                    },
                    modifier = Modifier.sizeIn(minWidth = 54.dp),
                ) {
                    val itemColor = if (i == NavState.selected)
                        NavState.themeColor
                    else Color.White
                    // Soft dark shadow copy behind the icon
                    // and text shadow below: white labels stay
                    // readable over light content refracting
                    // through the capsule.
                    Box(contentAlignment = Alignment.Center) {
                        Icon(
                            tabIcons[i], null,
                            tint = Color.Black.copy(alpha = 0.35f),
                            modifier = Modifier.offset {
                                IntOffset(0, 2)
                            },
                        )
                        Icon(tabIcons[i], label, tint = itemColor)
                    }
                    Text(
                        label, fontSize = 11.sp, lineHeight = 14.sp,
                        color = itemColor,
                        style = TextStyle(
                            shadow = Shadow(
                                color = Color.Black.copy(alpha = 0.45f),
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

/** Java-friendly entry point (MainActivity is Java). */
fun androidx.compose.ui.platform.ComposeView.setXMailboxContent(
    webView: WebView,
    onSelect: (String) -> Unit,
) {
    setContent { XMailboxRoot(webView, onSelect) }
}
