// Based on the compose-miuix-ui/miuix example (Apache-2.0), itself adapted from Kyant0/AndroidLiquidGlass (Apache-2.0); ported via Miuzarte/ScrcpyForAndroid (Apache-2.0).
// Copied from freddy's own bodle-voice (X配音) v1.1.13 glass package at his request
// (2026-12-24: reference that project's nav bar); package renamed only.
package com.freddy.xmailbox.glass

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.EaseOut
import androidx.compose.animation.core.spring
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.ui.platform.LocalViewConfiguration
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.dropShadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.graphics.shadow.Shadow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.util.fastCoerceIn
import androidx.compose.ui.util.fastRoundToInt
import androidx.compose.ui.util.lerp
import com.freddy.xmailbox.glass.*
import com.freddy.xmailbox.glass.DampedDragAnimation
import com.freddy.xmailbox.glass.InteractiveHighlight
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch
import com.kyant.backdrop.*
import com.kyant.backdrop.backdrops.*
import com.kyant.backdrop.effects.*
import com.kyant.backdrop.highlight.Highlight
import com.kyant.backdrop.highlight.HighlightStyle
import kotlin.math.*

val LocalFloatingBottomBarTabScale = staticCompositionLocalOf { { 1f } }

// --- iOS specular highlight (ported from the miuix example's IosLiquidGlassNavigationBar) ---

private val LocalIosTabScale = staticCompositionLocalOf { { 1f } }

private val iosIndicatorSpecular: Highlight = Highlight(
    width = 1.dp,
    blurRadius = 2.0.dp,
    alpha = 1f,
    style = HighlightStyle.Default(intensity = 0.12f, angle = 45f),
)

// Mirrors HighlightStyle.kt's LIGHT_REF — keep in sync.
private const val LIGHT_REF_X = 0.5f
private const val LIGHT_REF_Y = 0.7f
private const val GRAVITY_DIR_THRESHOLD_SQ = 0.01f
private const val GRAVITY_ANGLE_STEP_RAD = (3.0 * PI / 180.0).toFloat()

@Composable
private fun rememberQuantizedGravityAngle(): State<Float> {
    val tiltState = rememberDeviceTilt()
    return remember(tiltState) {
        derivedStateOf {
            val tilt = tiltState.value
            val gx = tilt.gravityX
            val gy = tilt.gravityY
            val gMagSq = gx * gx + gy * gy
            if (gMagSq > GRAVITY_DIR_THRESHOLD_SQ) {
                (atan2(gy, gx) / GRAVITY_ANGLE_STEP_RAD).roundToInt() * GRAVITY_ANGLE_STEP_RAD
            } else {
                (-PI / 2).toFloat()
            }
        }
    }
}

@Composable
private fun rememberGravityRotatedHighlight(
    base: Highlight,
    extraDegrees: Float,
): State<Highlight> {
    val gravityAngle = rememberQuantizedGravityAngle()
    return remember(gravityAngle, base, extraDegrees) {
        derivedStateOf {
            val baseStyle = base.style as HighlightStyle.Default
            val rad = gravityAngle.value + (extraDegrees * PI / 180.0).toFloat()
            base.copy(
                style = baseStyle.copy(
                    angle = (atan2(sin(rad), cos(rad)) * 180.0 / PI).toFloat(),
                ),
            )
        }
    }
}

@Composable
fun RowScope.FloatingBottomBarItem(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    content: @Composable ColumnScope.() -> Unit,
) {
    val scale = LocalFloatingBottomBarTabScale.current
    Column(
        modifier
            .clip(CircleShape)
            .clickable(
                interactionSource = null,
                indication = null,
                role = Role.Tab,
                onClick = onClick,
            )
            .fillMaxHeight()
            .weight(1f)
            .graphicsLayer {
                val currentScale = scale()
                scaleX = currentScale
                scaleY = currentScale
            },
        verticalArrangement = Arrangement.spacedBy(1.dp, Alignment.CenterVertically),
        horizontalAlignment = Alignment.CenterHorizontally,
        content = content,
    )
}

@Composable
fun FloatingBottomBar(
    modifier: Modifier = Modifier,
    selectedIndex: () -> Int,
    onSelected: (index: Int) -> Unit,
    backdrop: LayerBackdrop?,
    // 点在当前选中的指示器上（没拖动）：选中栏下面的按钮被指示器盖住收不到点击，由这里转发
    onReselect: () -> Unit = {},
    tabsCount: Int,
    isDarkTheme: Boolean = true,
    accent: Color = Color(0xFF5EA8FF),
    surfaceContainer: Color = Color(0xFF17171A),
    isBlurEnabled: Boolean = true,
    // Background alpha of the dock surface (settings transparency slider).
    containerAlpha: Float = 0.4f,
    // 液态玻璃关闭时的普通高斯模糊
    isGaussianBlurEnabled: Boolean = false,
    content: @Composable RowScope.() -> Unit,
) {
    val isInLightTheme = !isDarkTheme
    val isDark = isDarkTheme
    val accentColor = accent
    // 毛玻璃（isBlurEnabled=false）也要有和液态玻璃一样的半透明容器背景：
    // 之前 gaussian 路径把 containerColor 设成 Transparent，而绘制分支只在
    // isBlurEnabled 时 drawBackdrop，导致毛玻璃档背景整个消失。
    val containerColor = surfaceContainer.copy(containerAlpha.coerceIn(0.05f, 0.95f))

    val tabsBackdrop = rememberLayerBackdrop()
    val density = LocalDensity.current
    val isLtr = LocalLayoutDirection.current == LayoutDirection.Ltr
    val animationScope = rememberCoroutineScope()
    val pillShape = CircleShape

    var tabWidthPx by remember { mutableFloatStateOf(0f) }
    var totalWidthPx by remember { mutableFloatStateOf(0f) }

    val offsetAnimation = remember { Animatable(0f) }
    val panelOffset by remember(density) {
        derivedStateOf {
            if (totalWidthPx == 0f) {
                0f
            } else {
                val fraction = (offsetAnimation.value / totalWidthPx).fastCoerceIn(-1f, 1f)
                with(density) {
                    4f.dp.toPx() * fraction.sign * EaseOut.transform(abs(fraction))
                }
            }
        }
    }

    var currentIndex by remember(selectedIndex) { mutableIntStateOf(selectedIndex()) }

    class DampedDragAnimationHolder {
        var instance: DampedDragAnimation? = null
    }

    val holder = remember { DampedDragAnimationHolder() }
    val tapTrack = remember { floatArrayOf(0f, 0f) }  // [累计拖动 px, 按下时间 ms]
    val touchSlop = LocalViewConfiguration.current.touchSlop

    val dampedDragAnimation = remember(animationScope, tabsCount, density, isLtr) {
        DampedDragAnimation(
            animationScope = animationScope,
            initialValue = selectedIndex().toFloat(),
            valueRange = 0f..(tabsCount - 1).toFloat(),
            visibilityThreshold = 0.001f,
            initialScale = 1f,
            pressedScale = 78f / 56f,
            canDrag = { offset ->
                val anim = holder.instance ?: return@DampedDragAnimation true
                if (tabWidthPx == 0f) return@DampedDragAnimation false

                val currentValue = anim.value
                val indicatorX = currentValue * tabWidthPx
                val padding = with(density) { 4.dp.toPx() }
                val globalTouchX = if (isLtr) {
                    val touchX = indicatorX + offset.x
                    padding + touchX
                } else {
                    val touchX = totalWidthPx - padding - tabWidthPx - indicatorX + offset.x
                    touchX
                }
                globalTouchX in 0f..totalWidthPx
            },
            onDragStarted = { tapTrack[0] = 0f; tapTrack[1] = (android.os.SystemClock.uptimeMillis() % 100_000_000L).toFloat() },
            onDragStopped = {
                val held = (android.os.SystemClock.uptimeMillis() % 100_000_000L).toFloat() - tapTrack[1]
                if (tapTrack[0] < touchSlop && held in 0f..400f) onReselect()
                val targetIndex = targetValue.fastRoundToInt().fastCoerceIn(0, tabsCount - 1)
                currentIndex = targetIndex
                animateToValue(targetIndex.toFloat())
                animationScope.launch {
                    offsetAnimation.animateTo(0f, spring(1f, 300f, 0.5f))
                }
            },
            onDrag = { _, dragAmount ->
                tapTrack[0] += abs(dragAmount.x) + abs(dragAmount.y)
                if (tabWidthPx > 0) {
                    updateValue(
                        (targetValue + dragAmount.x / tabWidthPx * if (isLtr) 1f else -1f)
                            .fastCoerceIn(0f, (tabsCount - 1).toFloat()),
                    )
                    animationScope.launch {
                        offsetAnimation.snapTo(offsetAnimation.value + dragAmount.x)
                    }
                }
            },
        ).also { holder.instance = it }
    }

    LaunchedEffect(selectedIndex) {
        snapshotFlow { selectedIndex() }.collectLatest { currentIndex = it }
    }
    LaunchedEffect(dampedDragAnimation) {
        snapshotFlow { currentIndex }.drop(1).collectLatest { index ->
            dampedDragAnimation.animateToValue(index.toFloat())
            onSelected(index)
        }
    }

    val interactiveHighlight = remember(animationScope, tabWidthPx) {
        InteractiveHighlight(
            animationScope = animationScope,
            position = { size, _ ->
                Offset(
                    if (isLtr) {
                        (dampedDragAnimation.value + 0.5f) * tabWidthPx + panelOffset
                    } else {
                        size.width - (dampedDragAnimation.value + 0.5f) * tabWidthPx + panelOffset
                    },
                    size.height / 2f,
                )
            },
        )
    }

    val baseHighlight = rememberGravityRotatedHighlight(iosIndicatorSpecular, extraDegrees = -45f)
    val pillHighlight = rememberGravityRotatedHighlight(iosIndicatorSpecular, extraDegrees = 90f)

    val combinedBackdrop = backdrop?.let { rememberCombinedBackdrop(it, tabsBackdrop) }

    Box(
        modifier = modifier.width(IntrinsicSize.Min),
        contentAlignment = Alignment.CenterStart,
    ) {
        Row(
            Modifier
                .onGloballyPositioned { coords ->
                    totalWidthPx = coords.size.width.toFloat()
                    val contentWidthPx = totalWidthPx - with(density) { 8.dp.toPx() }
                    tabWidthPx = contentWidthPx / tabsCount
                }
                .graphicsLayer { translationX = panelOffset }
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = {},
                )
                .dropShadow(
                    shape = pillShape,
                    shadow = Shadow(
                        radius = 10.dp,
                        color = Color.Black,
                        alpha = if (isDark) 0.2f else 0.1f,
                    ),
                )
                .then(
                    if (backdrop != null && (isBlurEnabled || isGaussianBlurEnabled)) {
                        Modifier.drawBackdrop(
                            backdrop = backdrop,
                            shape = { pillShape },
                            effects = {
                                padding = maxOf(padding, 40.dp.toPx())
                                vibrancy()
                                if (isBlurEnabled) {
                                    blur(4.dp.toPx())
                                    lens(
                                        refractionHeight = 24.dp.toPx(),
                                        refractionAmount = 24.dp.toPx(),
                                    )
                                } else {
                                    // 毛玻璃：大半径高斯模糊，无折射
                                    blur(18.dp.toPx())
                                }
                            },
                            highlight = { baseHighlight.value.copy(alpha = 0.75f) },
                            layerBlock = {
                                if (isBlurEnabled) {
                                    val progress = dampedDragAnimation.pressProgress
                                    val scale = lerp(1f, 1f + 16f.dp.toPx() / size.width, progress)
                                    scaleX = scale
                                    scaleY = scale
                                }
                            },
                            onDrawSurface = {
                                // Resting capsule slightly
                                // brighter (less dark tint);
                                // pressed returns to the full
                                // container alpha (freddy,
                                // 2026-12-25).
                                val progress =
                                    dampedDragAnimation.pressProgress
                                drawRect(
                                    containerColor.copy(
                                        alpha = containerColor.alpha *
                                            lerp(0.72f, 1f, progress),
                                    ),
                                )
                            },
                        )
                    } else {
                        Modifier.background(
                            containerColor.copy(
                                alpha = containerColor.alpha * 0.72f,
                            ),
                            pillShape,
                        )
                    },
                )
                .then(if (isBlurEnabled) interactiveHighlight.modifier else Modifier)
                .height(64.dp)
                .padding(4.dp),
            verticalAlignment = Alignment.CenterVertically,
            content = content,
        )

        CompositionLocalProvider(
            LocalFloatingBottomBarTabScale provides {
                if (isBlurEnabled) lerp(1f, 1.2f, dampedDragAnimation.pressProgress)
                else 1f
            },
        ) {
            Row(
                Modifier
                    .clearAndSetSemantics {}
                    .alpha(0f)
                    .layerBackdrop(tabsBackdrop)
                    .graphicsLayer { translationX = panelOffset }
                    .then(
                        if (isBlurEnabled && backdrop != null) {
                            Modifier.drawBackdrop(
                                backdrop = backdrop,
                                shape = { pillShape },
                                effects = {
                                    val progress = dampedDragAnimation.pressProgress
                                    padding = maxOf(padding, 40.dp.toPx())
                                    vibrancy()
                                    blur(4.dp.toPx())
                                    lens(
                                        refractionHeight = 24.dp.toPx(),
                                        refractionAmount = 24.dp.toPx(),
                                    )
                                },
                                highlight = { baseHighlight.value.copy(alpha = dampedDragAnimation.pressProgress) },
                                // Transparent, not containerColor:
                                // this invisible row exists only so
                                // the droplet can refract the tinted
                                // tab icons; painting the dark
                                // container (#17171A) here made the
                                // droplet sample dark and render
                                // black over the transparent capsule
                                // (freddy, 2026-12-25: 「现在的水滴是
                                // 黑色的。颜色不对」).
                                onDrawSurface = { drawRect(Color.Transparent) },
                            )
                        } else {
                            Modifier
                        },
                    )
                    .then(if (isBlurEnabled) interactiveHighlight.modifier else Modifier)
                    .height(56.dp)
                    .padding(horizontal = 4.dp)
                    .graphicsLayer(colorFilter = ColorFilter.tint(accentColor)),
                verticalAlignment = Alignment.CenterVertically,
                content = content,
            )
        }

        if (tabWidthPx > 0f) {
            Box(
                Modifier
                    .padding(horizontal = 4.dp)
                    .graphicsLayer {
                        val contentWidth = totalWidthPx - with(density) { 8.dp.toPx() }
                        val singleTabWidth = contentWidth / tabsCount

                        val progressOffset = dampedDragAnimation.value * singleTabWidth

                        translationX = if (isLtr) {
                            progressOffset + panelOffset
                        } else {
                            -progressOffset + panelOffset
                        }
                    }
                    .then(if (isBlurEnabled) interactiveHighlight.gestureModifier else Modifier)
                    .then(dampedDragAnimation.modifier)
                    .then(
                        if (isBlurEnabled && combinedBackdrop != null) {
                            Modifier.drawBackdrop(
                                backdrop = combinedBackdrop,
                                shape = { pillShape },
                                effects = {
                                    val progress = dampedDragAnimation.pressProgress
                                    lens(
                                        refractionHeight = 10.dp.toPx() * progress,
                                        refractionAmount = 14.dp.toPx() * progress,
                                        depthEffect = true,
                                        chromaticAberration = true,
                                    )
                                },
                                highlight = { pillHighlight.value.copy(alpha = dampedDragAnimation.pressProgress) },
                                layerBlock = {
                                    if (isBlurEnabled) {
                                        scaleX = dampedDragAnimation.scaleX
                                        scaleY = dampedDragAnimation.scaleY
                                        val velocity = dampedDragAnimation.velocity / 10f
                                        scaleX /= 1f - (velocity * 0.75f).fastCoerceIn(-0.2f, 0.2f)
                                        scaleY *= 1f - (velocity * 0.25f).fastCoerceIn(-0.2f, 0.2f)
                                    }
                                },
                                onDrawSurface = {
                                    val progress =
                                        if (isBlurEnabled) dampedDragAnimation.pressProgress else 0f
                                    // Light glass droplet (freddy,
                                    // 2026-12-25): pure translucent
                                    // white, NO theme-accent tint
                                    // (「水滴不要带主题颜色」), never
                                    // black. The bodle-voice original
                                    // drew White 0.1 over a backdrop
                                    // of real page content; here the
                                    // capsule middle is truly
                                    // transparent, so 0.1 white over
                                    // the dark container tint read as
                                    // a black droplet. 0.34 pure
                                    // white keeps it light glass
                                    // in both page modes, easing to
                                    // ~0.22 white while pressed so the
                                    // refraction shows through.
                                    drawRect(
                                        color = Color.White.copy(0.34f),
                                        alpha = 1f - 0.35f * progress,
                                    )
                                },
                            )
                        } else {
                            Modifier
                                .clip(pillShape)
                                .background(Color.White.copy(alpha = 0.34f), pillShape)
                        },
                    )
                    .then(
                        if (isBlurEnabled && combinedBackdrop != null) {
                            Modifier.innerShadow(pillShape) {
                                InnerShadow(
                                    radius = 8.dp * dampedDragAnimation.pressProgress,
                                    color = Color.Black.copy(alpha = 0.15f),
                                    alpha = dampedDragAnimation.pressProgress,
                                )
                            }
                        } else {
                            Modifier
                        },
                    )
                    .height(56.dp)
                    .width(with(density) { ((totalWidthPx - 8.dp.toPx()) / tabsCount).toDp() }),
            )
        }
    }
}
