package com.freddy.xmailbox;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapShader;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.RuntimeShader;
import android.graphics.Shader;
import android.os.Build;
import android.view.MotionEvent;
import android.view.View;
import android.webkit.WebView;

/**
 * Floating liquid-glass bottom bar, copied from MicMask's navigation
 * (https://github.com/Taocrypt/MicMask, GPL-3.0): the refraction lens
 * shader below is MicMask's Lens.kt, itself adapted from
 * Kyant0/AndroidLiquidGlass (Apache-2.0). The backdrop is a live
 * snapshot of the WebView behind the bar, refracted at the edges
 * with chromatic dispersion, exactly like the original.
 */
public class NativeNavView extends View {

    public interface Listener {
        void onSelect(String name);
    }

    private static final String[] NAMES = {"all", "bound", "invalid", "mine"};
    private static final String[] LABELS = {"全部账号", "已绑定", "令牌失效", "设置"};

    // MicMask Lens.kt rounded-rect refraction shader with dispersion.
    private static final String SHADER =
            "uniform shader content;\n"
            + "uniform float2 size;\n"
            + "uniform float2 offset;\n"
            + "uniform float4 cornerRadii;\n"
            + "uniform float refractionHeight;\n"
            + "uniform float refractionAmount;\n"
            + "uniform float depthEffect;\n"
            + "uniform float chromaticAberration;\n"
            + "float radiusAt(float2 coord, float4 radii) {\n"
            + "    if (coord.x >= 0.0) {\n"
            + "        if (coord.y <= 0.0) return radii.y;\n"
            + "        else return radii.z;\n"
            + "    } else {\n"
            + "        if (coord.y <= 0.0) return radii.x;\n"
            + "        else return radii.w;\n"
            + "    }\n"
            + "}\n"
            + "float sdRoundedRect(float2 coord, float2 halfSize, float radius) {\n"
            + "    float2 cornerCoord = abs(coord) - (halfSize - float2(radius));\n"
            + "    float outside = length(max(cornerCoord, 0.0)) - radius;\n"
            + "    float inside = min(max(cornerCoord.x, cornerCoord.y), 0.0);\n"
            + "    return outside + inside;\n"
            + "}\n"
            + "float2 gradSdRoundedRect(float2 coord, float2 halfSize, float radius) {\n"
            + "    float2 cornerCoord = abs(coord) - (halfSize - float2(radius));\n"
            + "    if (cornerCoord.x >= 0.0 || cornerCoord.y >= 0.0) {\n"
            + "        return sign(coord) * normalize(max(cornerCoord, 0.0));\n"
            + "    } else {\n"
            + "        float gradX = step(cornerCoord.y, cornerCoord.x);\n"
            + "        return sign(coord) * float2(gradX, 1.0 - gradX);\n"
            + "    }\n"
            + "}\n"
            + "float circleMap(float x) {\n"
            + "    return 1.0 - sqrt(1.0 - x * x);\n"
            + "}\n"
            + "half4 main(float2 coord) {\n"
            + "    float2 halfSize = size * 0.5;\n"
            + "    float2 centeredCoord = (coord + offset) - halfSize;\n"
            + "    float radius = radiusAt(centeredCoord, cornerRadii);\n"
            + "    float sd = sdRoundedRect(centeredCoord, halfSize, radius);\n"
            + "    if (-sd >= refractionHeight) {\n"
            + "        return content.eval(coord);\n"
            + "    }\n"
            + "    sd = min(sd, 0.0);\n"
            + "    float d = circleMap(1.0 - -sd / refractionHeight) * refractionAmount;\n"
            + "    float gradRadius = min(radius * 1.5, min(halfSize.x, halfSize.y));\n"
            + "    float2 grad = normalize(gradSdRoundedRect(centeredCoord, halfSize, gradRadius)"
            + "        + depthEffect * normalize(centeredCoord));\n"
            + "    float2 refractedCoord = coord + d * grad;\n"
            + "    float dispersionIntensity = chromaticAberration"
            + "        * ((centeredCoord.x * centeredCoord.y) / (halfSize.x * halfSize.y));\n"
            + "    float2 dispersedCoord = d * grad * dispersionIntensity;\n"
            + "    half4 color = half4(0.0);\n"
            + "    half4 red = content.eval(refractedCoord + dispersedCoord);\n"
            + "    color.r += red.r / 3.5; color.a += red.a / 7.0;\n"
            + "    half4 orange = content.eval(refractedCoord + dispersedCoord * (2.0 / 3.0));\n"
            + "    color.r += orange.r / 3.5; color.g += orange.g / 7.0; color.a += orange.a / 7.0;\n"
            + "    half4 yellow = content.eval(refractedCoord + dispersedCoord * (1.0 / 3.0));\n"
            + "    color.r += yellow.r / 3.5; color.g += yellow.g / 3.5; color.a += yellow.a / 7.0;\n"
            + "    half4 green = content.eval(refractedCoord);\n"
            + "    color.g += green.g / 3.5; color.a += green.a / 7.0;\n"
            + "    half4 cyan = content.eval(refractedCoord - dispersedCoord * (1.0 / 3.0));\n"
            + "    color.g += cyan.g / 3.5; color.b += cyan.b / 3.0; color.a += cyan.a / 7.0;\n"
            + "    half4 blue = content.eval(refractedCoord - dispersedCoord * (2.0 / 3.0));\n"
            + "    color.b += blue.b / 3.0; color.a += blue.a / 7.0;\n"
            + "    half4 purple = content.eval(refractedCoord - dispersedCoord);\n"
            + "    color.r += purple.r / 7.0; color.b += purple.b / 3.0; color.a += purple.a / 7.0;\n"
            + "    return color;\n"
            + "}\n";

    private final WebView webView;
    private final Listener listener;
    private final float density;
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint iconPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private int selected = 0;
    private float indicatorX = -1f; // px, left edge of indicator slot
    private boolean pressing = false;
    private float pressScale = 1f;
    private int alphaPercent = 75;
    private boolean dark = false;
    private int themeColor = Color.rgb(0x17, 0x62, 0x4a);
    private boolean liquid = true;
    private Bitmap backdrop;
    private long lastCapture = 0;

    public NativeNavView(Context context, WebView webView, Listener listener) {
        super(context);
        this.webView = webView;
        this.listener = listener;
        this.density = context.getResources().getDisplayMetrics().density;
        textPaint.setTextAlign(Paint.Align.CENTER);
        iconPaint.setStyle(Paint.Style.STROKE);
        iconPaint.setStrokeCap(Paint.Cap.ROUND);
        iconPaint.setStrokeJoin(Paint.Join.ROUND);
        setElevation(18 * density);
    }

    public void setStyle(int alphaPercent, boolean dark, int themeColor,
                         boolean liquid) {
        this.alphaPercent = alphaPercent;
        this.dark = dark;
        this.themeColor = themeColor;
        this.liquid = liquid;
        invalidate();
    }

    public void setSelected(int index) {
        selected = Math.max(0, Math.min(NAMES.length - 1, index));
        invalidate();
    }

    private float dp(float value) {
        return value * density;
    }

    private void captureBackdrop() {
        long now = System.currentTimeMillis();
        if (now - lastCapture < 50 && backdrop != null) {
            return;
        }
        lastCapture = now;
        int w = getWidth();
        int h = getHeight();
        if (w <= 0 || h <= 0 || webView.getWidth() <= 0) {
            return;
        }
        if (backdrop == null || backdrop.getWidth() != w
                || backdrop.getHeight() != h) {
            backdrop = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888);
        }
        Canvas canvas = new Canvas(backdrop);
        canvas.clipRect(0, 0, w, h);
        canvas.translate(-getLeft(), -getTop());
        webView.draw(canvas);
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        float w = getWidth();
        float h = getHeight();
        float pad = dp(4);
        float slot = (w - pad * 2) / NAMES.length;
        float targetX = pad + selected * slot;
        if (indicatorX < 0) {
            indicatorX = targetX;
        }
        // Spring toward target.
        indicatorX += (targetX - indicatorX) * 0.22f;
        if (Math.abs(targetX - indicatorX) > 0.5f) {
            postInvalidateOnAnimation();
        } else {
            indicatorX = targetX;
        }
        float targetScale = pressing ? 1.18f : 1f;
        pressScale += (targetScale - pressScale) * 0.3f;
        if (Math.abs(targetScale - pressScale) > 0.005f) {
            postInvalidateOnAnimation();
        }

        captureBackdrop();
        RectF bar = new RectF(0, 0, w, h);
        float barRadius = h / 2f;

        // Bar body: refracted backdrop (liquid) or frosted tint.
        if (liquid && Build.VERSION.SDK_INT >= 33 && backdrop != null) {
            RuntimeShader shader = new RuntimeShader(SHADER);
            shader.setInputShader("content", new BitmapShader(
                    backdrop, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP));
            shader.setFloatUniform("size", w, h);
            shader.setFloatUniform("offset", 0f, 0f);
            shader.setFloatUniform("cornerRadii",
                    barRadius, barRadius, barRadius, barRadius);
            shader.setFloatUniform("refractionHeight", dp(24));
            shader.setFloatUniform("refractionAmount", -dp(24));
            shader.setFloatUniform("depthEffect", 0f);
            shader.setFloatUniform("chromaticAberration", 0.6f);
            paint.setShader(shader);
            paint.setColor(Color.WHITE);
            // Slider drives how much of the refracted backdrop shows:
            // 30% = almost fully clear, 100% = solid glass.
            paint.setAlpha(Math.round(40 + (alphaPercent - 30) / 70f * 215f));
            canvas.drawRoundRect(bar, barRadius, barRadius, paint);
            paint.setAlpha(255);
            paint.setShader(null);
        }
        int tintAlpha = Math.round((alphaPercent - 30) / 70f * 72f);
        paint.setColor(dark
                ? Color.argb(tintAlpha, 18, 22, 20)
                : Color.argb(tintAlpha, 255, 255, 255));
        canvas.drawRoundRect(bar, barRadius, barRadius, paint);
        // Rim highlight.
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(dp(1));
        paint.setColor(dark
                ? Color.argb(90, 255, 255, 255)
                : Color.argb(200, 255, 255, 255));
        canvas.drawRoundRect(bar, barRadius, barRadius, paint);
        paint.setStyle(Paint.Style.FILL);

        // Indicator capsule (magnifies while pressing, like MicMask).
        float indW = slot * pressScale;
        float indH = (h - dp(8)) * (pressing ? 1.22f : 1f);
        float indCx = indicatorX + slot / 2f;
        RectF ind = new RectF(indCx - indW / 2f, (h - indH) / 2f,
                indCx + indW / 2f, (h + indH) / 2f);
        float indRadius = indH / 2f;
        if (liquid && Build.VERSION.SDK_INT >= 33 && backdrop != null) {
            RuntimeShader shader = new RuntimeShader(SHADER);
            shader.setInputShader("content", new BitmapShader(
                    backdrop, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP));
            shader.setFloatUniform("size", ind.width(), ind.height());
            shader.setFloatUniform("offset", -ind.left, -ind.top);
            shader.setFloatUniform("cornerRadii",
                    indRadius, indRadius, indRadius, indRadius);
            shader.setFloatUniform("refractionHeight", dp(16));
            shader.setFloatUniform("refractionAmount", -dp(20));
            shader.setFloatUniform("depthEffect", 1f);
            shader.setFloatUniform("chromaticAberration", 0.9f);
            paint.setShader(shader);
            paint.setColor(Color.WHITE);
            canvas.drawRoundRect(ind, indRadius, indRadius, paint);
            paint.setShader(null);
        }
        paint.setColor(Color.argb(dark ? 46 : 30,
                Color.red(themeColor), Color.green(themeColor),
                Color.blue(themeColor)));
        canvas.drawRoundRect(ind, indRadius, indRadius, paint);
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeWidth(dp(1.2f));
        paint.setColor(Color.argb(dark ? 130 : 220, 255, 255, 255));
        canvas.drawRoundRect(ind, indRadius, indRadius, paint);
        paint.setStyle(Paint.Style.FILL);

        // Icons + labels.
        for (int i = 0; i < NAMES.length; i++) {
            float cx = pad + slot * i + slot / 2f;
            boolean active = i == selected;
            int color = active ? themeColor
                    : (dark ? Color.rgb(230, 235, 232)
                            : Color.rgb(28, 43, 37));
            float scale = active ? pressScale : 1f;
            canvas.save();
            canvas.translate(cx, h / 2f);
            canvas.scale(scale, scale);
            canvas.translate(-cx, -h / 2f);
            drawIcon(canvas, i, cx, h / 2f - dp(9), color);
            textPaint.setColor(color);
            textPaint.setTextSize(dp(11));
            textPaint.setFakeBoldText(active);
            canvas.drawText(LABELS[i], cx, h / 2f + dp(20), textPaint);
            canvas.restore();
        }

    }

    private void drawIcon(Canvas canvas, int index, float cx, float cy,
                          int color) {
        iconPaint.setColor(color);
        iconPaint.setStrokeWidth(dp(1.8f));
        float s = dp(11);
        Path path = new Path();
        switch (index) {
            case 0: // mail
                canvas.drawRoundRect(new RectF(cx - s, cy - s * 0.72f,
                        cx + s, cy + s * 0.72f), dp(3), dp(3), iconPaint);
                path.moveTo(cx - s, cy - s * 0.55f);
                path.lineTo(cx, cy + s * 0.25f);
                path.lineTo(cx + s, cy - s * 0.55f);
                canvas.drawPath(path, iconPaint);
                break;
            case 1: // shield
                path.moveTo(cx, cy - s);
                path.lineTo(cx + s * 0.85f, cy - s * 0.55f);
                path.lineTo(cx + s * 0.85f, cy + s * 0.15f);
                path.quadTo(cx + s * 0.85f, cy + s * 0.8f, cx, cy + s);
                path.quadTo(cx - s * 0.85f, cy + s * 0.8f,
                        cx - s * 0.85f, cy + s * 0.15f);
                path.lineTo(cx - s * 0.85f, cy - s * 0.55f);
                path.close();
                canvas.drawPath(path, iconPaint);
                path.reset();
                path.moveTo(cx - s * 0.38f, cy);
                path.lineTo(cx - s * 0.1f, cy + s * 0.3f);
                path.lineTo(cx + s * 0.42f, cy - s * 0.32f);
                canvas.drawPath(path, iconPaint);
                break;
            case 2: // key
                canvas.drawCircle(cx - s * 0.35f, cy - s * 0.35f,
                        s * 0.52f, iconPaint);
                path.moveTo(cx + s * 0.05f, cy + s * 0.05f);
                path.lineTo(cx + s, cy + s);
                path.moveTo(cx + s * 0.55f, cy + s * 0.55f);
                path.lineTo(cx + s * 0.95f, cy + s * 0.2f);
                path.moveTo(cx + s * 0.8f, cy + s * 0.8f);
                path.lineTo(cx + s * 1.1f, cy + s * 0.5f);
                canvas.drawPath(path, iconPaint);
                break;
            default: // gear
                canvas.drawCircle(cx, cy, s * 0.42f, iconPaint);
                for (int k = 0; k < 8; k++) {
                    double angle = k * Math.PI / 4;
                    float x1 = cx + (float) Math.cos(angle) * s * 0.68f;
                    float y1 = cy + (float) Math.sin(angle) * s * 0.68f;
                    float x2 = cx + (float) Math.cos(angle) * s;
                    float y2 = cy + (float) Math.sin(angle) * s;
                    canvas.drawLine(x1, y1, x2, y2, iconPaint);
                }
                break;
        }
    }

    @Override
    public boolean onTouchEvent(MotionEvent event) {
        float pad = dp(4);
        float slot = (getWidth() - pad * 2) / NAMES.length;
        int index = (int) ((event.getX() - pad) / slot);
        index = Math.max(0, Math.min(NAMES.length - 1, index));
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                pressing = true;
                setSelected(index);
                invalidate();
                return true;
            case MotionEvent.ACTION_MOVE:
                if (index != selected) {
                    setSelected(index);
                }
                invalidate();
                return true;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                pressing = false;
                invalidate();
                if (event.getActionMasked() == MotionEvent.ACTION_UP
                        && listener != null) {
                    listener.onSelect(NAMES[selected]);
                }
                return true;
            default:
                return super.onTouchEvent(event);
        }
    }
}
