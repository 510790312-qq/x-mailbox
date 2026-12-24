package com.freddy.xmailbox

import android.webkit.WebView
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import kotlin.math.roundToInt
import kotlinx.coroutines.launch

/**
 * Bottom navigation host.
 *
 * Why this no longer uses MicMask's FloatingBottomBar container
 * (the glass files remain in the tree, unused): freddy's design
 * (2026-12-23) is a capsule whose middle is transparent with
 * only the outer rim carrying the glass edge -- 「就导航背景
 * 外描边跟水滴玻璃一样有折射就可以了中间就是透的」.
 * The component cannot render that. Its container colour is
 * hardcoded from the theme (surfaceContainer): with liquid
 * blur on it is surfaceContainer at 0.4 alpha drawn over a
 * drawBackdrop shader (vibrancy + blur + lens) sampling the
 * backdrop layer; with blur off it is opaque surfaceContainer.
 * There is no transparent-container parameter. Feeding it an
 * empty transparent backdrop (1.6.25) made the shader render
 * the transparent-black layer as opaque black, plus the 0.4
 * dark container on top -- a solid black capsule on freddy's
 * phone, after 1.6.24's opaque grey from snapshot filling.
 *
 * So the capsule is built here in the host: genuinely
 * transparent middle (only a slider-controlled faint tint,
 * zero at full transparency), glass rim on the outer edge
 * only, selected droplet pill that slides and magnifies on
 * press/drag. Draw order: WebView page -> faint tint -> rim
 * -> droplet -> icons/labels. Nothing paints opaque black or
 * grey over the middle, nothing captures the page, so no
 * flicker, lag, ghost text or grey/black block.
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
 * Middle tint alpha for the settings transparency slider
 * (30..100, default 75): full (100) = no tint at all, the
 * page shows through untouched; default 75 = 0.11 faint
 * backing so white labels stay readable; low (30) = 0.30.
 */
internal fun navMiddleTintAlpha(alphaPercent: Int): Float =
    ((100 - alphaPercent.coerceIn(30, 100)) / 70f) * 0.30f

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
    // No statusBarsPadding here: MainActivity's root View
    // already pads for the status bar; adding it again in
    // Compose double-counted the inset and left a large blank
    // band above the hero poster (freddy, 2026-12-23).
    Box(Modifier.fillMaxSize()) {
        AndroidView(
            factory = { webView },
            modifier = Modifier.fillMaxSize(),
        )
        HostNavCapsule(
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .navigationBarsPadding()
                .padding(bottom = 12.dp, start = 12.dp, end = 12.dp),
            onSelect = onSelect,
        )
    }
}

@Composable
private fun HostNavCapsule(
    modifier: Modifier = Modifier,
    onSelect: (String) -> Unit,
) {
    val density = LocalDensity.current
    val scope = rememberCoroutineScope()
    val droplet = remember { Animatable(NavState.selected.toFloat()) }
    var pressed by remember { mutableStateOf(false) }
    var dragging by remember { mutableStateOf(false) }
    var capsuleWidthPx by remember { mutableFloatStateOf(0f) }
    val padPx = with(density) { 4.dp.toPx() }
    val tabWidthPx = if (capsuleWidthPx > 0f)
        (capsuleWidthPx - padPx * 2) / tabNames.size else 0f

    fun indexFloat(x: Float): Float =
        if (tabWidthPx <= 0f) NavState.selected.toFloat()
        else ((x - padPx) / tabWidthPx - 0.5f)
            .coerceIn(0f, (tabNames.size - 1).toFloat())

    fun select(index: Int) {
        NavState.selected = index
        onSelect(tabNames[index])
    }

    LaunchedEffect(NavState.selected) {
        if (!dragging) {
            droplet.animateTo(
                NavState.selected.toFloat(),
                spring(dampingRatio = 0.82f, stiffness = 380f),
            )
        }
    }

    val rim = navRimAlpha(NavState.alphaPercent) *
        if (NavState.liquid) 1f else 0.6f
    // Frosted mode: a milkier middle; liquid: near-clear.
    val tintAlpha = navMiddleTintAlpha(NavState.alphaPercent) +
        if (NavState.liquid) 0f else 0.18f
    val dropletScale by animateFloatAsState(
        if (pressed) 1.16f else 1f, label = "dropletScale")

    Box(
        modifier = modifier
            .widthIn(max = 420.dp)
            .fillMaxWidth()
            .height(64.dp)
            .onSizeChanged { capsuleWidthPx = it.width.toFloat() }
            .shadow(
                elevation = 10.dp,
                shape = CircleShape,
                clip = false,
                ambientColor = Color.Black.copy(alpha = 0.35f),
                spotColor = Color.Black.copy(alpha = 0.35f),
            )
            // Transparent middle: only the faint slider tint.
            .background(
                Color.Black.copy(alpha = tintAlpha), CircleShape)
            // Glass rim: bright top specular edge, faint
            // sides, light bottom edge.
            .border(
                width = 1.5.dp,
                brush = Brush.verticalGradient(
                    colors = listOf(
                        Color.White.copy(alpha = 0.95f * rim),
                        Color.White.copy(alpha = 0.30f * rim),
                        Color.White.copy(alpha = 0.16f * rim),
                        Color.White.copy(alpha = 0.55f * rim),
                    ),
                ),
                shape = CircleShape,
            )
            // Fainter inner rim line for glass depth.
            .drawWithContent {
                drawContent()
                val inset = 2.2f * density.density
                val r = size.height / 2f - inset
                drawRoundRect(
                    brush = Brush.verticalGradient(
                        colors = listOf(
                            Color.White.copy(alpha = 0.38f * rim),
                            Color.Transparent,
                            Color.Black.copy(alpha = 0.16f * rim),
                        ),
                    ),
                    topLeft = Offset(inset, inset),
                    size = androidx.compose.ui.geometry.Size(
                        size.width - inset * 2,
                        size.height - inset * 2),
                    cornerRadius = CornerRadius(r, r),
                    style = Stroke(width = 1f * density.density),
                )
            }
            .pointerInput(tabWidthPx) {
                detectTapGestures(
                    onPress = {
                        pressed = true
                        tryAwaitRelease()
                        pressed = false
                    },
                    onTap = { offset ->
                        select(indexFloat(offset.x).roundToInt()
                            .coerceIn(0, tabNames.size - 1))
                    },
                )
            }
            .pointerInput(tabWidthPx) {
                detectDragGestures(
                    onDragStart = { offset ->
                        pressed = true
                        dragging = true
                        scope.launch {
                            droplet.snapTo(indexFloat(offset.x))
                        }
                    },
                    onDragEnd = {
                        pressed = false
                        dragging = false
                        select(droplet.value.roundToInt()
                            .coerceIn(0, tabNames.size - 1))
                    },
                    onDragCancel = {
                        pressed = false
                        dragging = false
                        scope.launch {
                            droplet.animateTo(
                                NavState.selected.toFloat(),
                                spring(
                                    dampingRatio = 0.82f,
                                    stiffness = 380f),
                            )
                        }
                    },
                    onDrag = { change, _ ->
                        change.consume()
                        scope.launch {
                            droplet.snapTo(
                                indexFloat(change.position.x))
                        }
                    },
                )
            },
    ) {
        // Selected droplet pill: translucent white glass with
        // its own rim, magnifies while pressed/dragging. No
        // clipping anywhere on the capsule, so the magnified
        // droplet draws complete on all four sides.
        if (tabWidthPx > 0f) {
            Box(
                Modifier
                    .align(Alignment.CenterStart)
                    .offset {
                        IntOffset(
                            (padPx + droplet.value * tabWidthPx)
                                .roundToInt(), 0)
                    }
                    .width(with(density) { tabWidthPx.toDp() })
                    .height(56.dp)
                    .graphicsLayer {
                        scaleX = dropletScale
                        scaleY = dropletScale
                    }
                    .background(
                        Color.White.copy(
                            alpha = if (pressed) 0.24f else 0.16f),
                        CircleShape)
                    .border(
                        width = 1.dp,
                        brush = Brush.verticalGradient(
                            colors = listOf(
                                Color.White.copy(
                                    alpha = 0.85f * rim),
                                Color.White.copy(
                                    alpha = 0.25f * rim),
                                Color.White.copy(
                                    alpha = 0.50f * rim),
                            ),
                        ),
                        shape = CircleShape,
                    ),
            )
        }
        Row(
            Modifier
                .fillMaxSize()
                .padding(horizontal = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            tabLabels.forEachIndexed { i, label ->
                val itemColor = if (i == NavState.selected)
                    NavState.themeColor else Color.White
                val itemScale by animateFloatAsState(
                    if (pressed && i == NavState.selected)
                        1.14f else 1f,
                    label = "itemScale",
                )
                Column(
                    Modifier
                        .weight(1f)
                        .fillMaxHeight()
                        .graphicsLayer {
                            scaleX = itemScale
                            scaleY = itemScale
                        },
                    verticalArrangement = Arrangement.spacedBy(
                        1.dp, Alignment.CenterVertically),
                    horizontalAlignment =
                        Alignment.CenterHorizontally,
                ) {
                    // Soft dark shadow copy behind the icon and
                    // text shadow below: the middle is
                    // transparent, so white labels need this to
                    // stay readable over a white page without
                    // an opaque backing.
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

/** Java-friendly entry point (MainActivity is Java). */
fun androidx.compose.ui.platform.ComposeView.setXMailboxContent(
    webView: WebView,
    onSelect: (String) -> Unit,
) {
    setContent { XMailboxRoot(webView, onSelect) }
}
