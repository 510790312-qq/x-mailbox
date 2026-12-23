package com.freddy.xmailbox;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.ImageFormat;
import android.graphics.Matrix;
import android.graphics.RectF;
import android.graphics.SurfaceTexture;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Size;
import android.view.Gravity;
import android.view.Surface;
import android.view.TextureView;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.TextView;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.MultiFormatReader;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.Result;
import com.google.zxing.common.HybridBinarizer;

import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;

/**
 * Native 2FA QR scanner (Camera2 preview + ZXing core decode).
 *
 * The WebView getUserMedia route failed on freddy's phone with a
 * permission error even though the manifest, runtime request and
 * WebChromeClient grant were all in place, so scanning no longer
 * depends on WebView media permissions or secure-context rules:
 * MainActivity requests the CAMERA runtime permission, then this
 * activity opens the camera directly. Result text returns via
 * setResult; the WebView imports it as before.
 */
public class ScanActivity extends Activity {

    public static final String EXTRA_TEXT = "scan_text";
    public static final String EXTRA_ERROR = "scan_error";

    private TextureView preview;
    private TextView status;
    private CameraDevice camera;
    private CameraCaptureSession session;
    private ImageReader imageReader;
    private HandlerThread thread;
    private Handler handler;
    private Size previewSize = new Size(1280, 720);
    private String cameraId;
    private boolean finished;
    private long lastDecodeAt;
    private String lastRejectedText;
    private final MultiFormatReader reader = new MultiFormatReader();

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Map<DecodeHintType, Object> hints = new EnumMap<>(DecodeHintType.class);
        hints.put(DecodeHintType.POSSIBLE_FORMATS,
                java.util.Collections.singletonList(BarcodeFormat.QR_CODE));
        hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);
        reader.setHints(hints);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);

        preview = new TextureView(this);
        preview.setLayoutParams(new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
        root.addView(preview);

        status = new TextView(this);
        status.setText("把 2FA 二维码对准取景框");
        status.setTextColor(Color.WHITE);
        status.setTextSize(17);
        status.setGravity(Gravity.CENTER);
        status.setPadding(32, 48, 32, 24);
        status.setBackgroundColor(Color.argb(140, 0, 0, 0));
        FrameLayout.LayoutParams statusParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        statusParams.gravity = Gravity.TOP;
        root.addView(status, statusParams);

        Button cancel = new Button(this);
        cancel.setText("取消扫描");
        cancel.setTextSize(16);
        FrameLayout.LayoutParams cancelParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        cancelParams.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        cancelParams.bottomMargin = 64;
        cancel.setOnClickListener(view -> finish());
        root.addView(cancel, cancelParams);

        setContentView(root);
        preview.setSurfaceTextureListener(new TextureView.SurfaceTextureListener() {
            @Override
            public void onSurfaceTextureAvailable(SurfaceTexture surface,
                                                  int width, int height) {
                openCamera();
            }

            @Override
            public void onSurfaceTextureSizeChanged(SurfaceTexture surface,
                                                    int width, int height) {
                configureTransform(width, height);
            }

            @Override
            public boolean onSurfaceTextureDestroyed(SurfaceTexture surface) {
                return true;
            }

            @Override
            public void onSurfaceTextureUpdated(SurfaceTexture surface) {
            }
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        thread = new HandlerThread("xmailbox-scan");
        thread.start();
        handler = new Handler(thread.getLooper());
        if (preview.isAvailable()) {
            openCamera();
        }
    }

    @Override
    protected void onPause() {
        closeCamera();
        if (thread != null) {
            thread.quitSafely();
            thread = null;
            handler = null;
        }
        super.onPause();
    }

    private void fail(String error) {
        if (finished) return;
        finished = true;
        Intent result = new Intent();
        result.putExtra(EXTRA_ERROR, error);
        setResult(RESULT_CANCELED, result);
        finish();
    }

    private void succeed(String text) {
        if (finished) return;
        finished = true;
        Intent result = new Intent();
        result.putExtra(EXTRA_TEXT, text);
        setResult(RESULT_OK, result);
        finish();
    }

    private void openCamera() {
        if (camera != null || finished) return;
        CameraManager manager =
                (CameraManager) getSystemService(CAMERA_SERVICE);
        try {
            String chosen = null;
            Size chosenSize = null;
            for (String id : manager.getCameraIdList()) {
                CameraCharacteristics characteristics =
                        manager.getCameraCharacteristics(id);
                Integer facing = characteristics.get(
                        CameraCharacteristics.LENS_FACING);
                StreamConfigurationMap map = characteristics.get(
                        CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
                if (map == null) continue;
                Size[] sizes = map.getOutputSizes(ImageFormat.YUV_420_888);
                if (sizes == null || sizes.length == 0) continue;
                Size best = chooseSize(sizes);
                if (facing != null
                        && facing == CameraCharacteristics.LENS_FACING_BACK) {
                    chosen = id;
                    chosenSize = best;
                    break;
                }
                if (chosen == null) {
                    chosen = id;
                    chosenSize = best;
                }
            }
            if (chosen == null) {
                fail("no-camera");
                return;
            }
            cameraId = chosen;
            previewSize = chosenSize;
            imageReader = ImageReader.newInstance(
                    previewSize.getWidth(), previewSize.getHeight(),
                    ImageFormat.YUV_420_888, 2);
            imageReader.setOnImageAvailableListener(
                    this::onImage, handler);
            manager.openCamera(cameraId, new CameraDevice.StateCallback() {
                @Override
                public void onOpened(CameraDevice device) {
                    camera = device;
                    startPreview();
                }

                @Override
                public void onDisconnected(CameraDevice device) {
                    device.close();
                    if (camera == device) camera = null;
                }

                @Override
                public void onError(CameraDevice device, int error) {
                    device.close();
                    if (camera == device) camera = null;
                    runOnUiThread(() -> fail("camera-error"));
                }
            }, handler);
        } catch (SecurityException e) {
            fail("denied");
        } catch (CameraAccessException | RuntimeException e) {
            fail("camera-error");
        }
    }

    private Size chooseSize(Size[] sizes) {
        Size best = sizes[0];
        long bestScore = Long.MAX_VALUE;
        for (Size size : sizes) {
            long pixels = (long) size.getWidth() * size.getHeight();
            // Prefer around 1280x720: sharp enough for QR, cheap to decode.
            long score = Math.abs(pixels - 1280L * 720L);
            if (score < bestScore) {
                bestScore = score;
                best = size;
            }
        }
        return best;
    }

    private void startPreview() {
        SurfaceTexture texture = preview.getSurfaceTexture();
        if (texture == null || camera == null) return;
        texture.setDefaultBufferSize(
                previewSize.getWidth(), previewSize.getHeight());
        configureTransform(preview.getWidth(), preview.getHeight());
        Surface previewSurface = new Surface(texture);
        List<Surface> surfaces = new ArrayList<>();
        surfaces.add(previewSurface);
        surfaces.add(imageReader.getSurface());
        try {
            camera.createCaptureSession(surfaces,
                    new CameraCaptureSession.StateCallback() {
                        @Override
                        public void onConfigured(CameraCaptureSession s) {
                            session = s;
                            try {
                                CaptureRequest.Builder builder =
                                        camera.createCaptureRequest(
                                                CameraDevice.TEMPLATE_PREVIEW);
                                builder.addTarget(previewSurface);
                                builder.addTarget(imageReader.getSurface());
                                builder.set(CaptureRequest.CONTROL_AF_MODE,
                                        CaptureRequest
                                                .CONTROL_AF_MODE_CONTINUOUS_PICTURE);
                                s.setRepeatingRequest(builder.build(),
                                        null, handler);
                            } catch (CameraAccessException
                                     | RuntimeException e) {
                                runOnUiThread(() -> fail("camera-error"));
                            }
                        }

                        @Override
                        public void onConfigureFailed(CameraCaptureSession s) {
                            runOnUiThread(() -> fail("camera-error"));
                        }
                    }, handler);
        } catch (CameraAccessException | RuntimeException e) {
            fail("camera-error");
        }
    }

    private void configureTransform(int viewWidth, int viewHeight) {
        if (viewWidth == 0 || viewHeight == 0) return;
        int rotation = getWindowManager().getDefaultDisplay().getRotation();
        Matrix matrix = new Matrix();
        RectF viewRect = new RectF(0, 0, viewWidth, viewHeight);
        RectF bufferRect = new RectF(
                0, 0, previewSize.getHeight(), previewSize.getWidth());
        float centerX = viewRect.centerX();
        float centerY = viewRect.centerY();
        if (rotation == Surface.ROTATION_90
                || rotation == Surface.ROTATION_270) {
            bufferRect.offset(centerX - bufferRect.centerX(),
                    centerY - bufferRect.centerY());
            matrix.setRectToRect(viewRect, bufferRect, Matrix.ScaleToFit.FILL);
            float scale = Math.max(
                    (float) viewHeight / previewSize.getHeight(),
                    (float) viewWidth / previewSize.getWidth());
            matrix.postScale(scale, scale, centerX, centerY);
            matrix.postRotate(90 * (rotation - 2), centerX, centerY);
        } else if (rotation == Surface.ROTATION_180) {
            matrix.postRotate(180, centerX, centerY);
        }
        preview.setTransform(matrix);
    }

    private void onImage(ImageReader readerRef) {
        Image image = null;
        try {
            image = readerRef.acquireLatestImage();
            if (image == null || finished) return;
            long now = System.currentTimeMillis();
            if (now - lastDecodeAt < 150) return;
            lastDecodeAt = now;
            String text = decode(image);
            if (text == null) return;
            String trimmed = text.trim();
            if (trimmed.toLowerCase().startsWith("otpauth://totp/")) {
                runOnUiThread(() -> succeed(trimmed));
            } else if (!trimmed.equals(lastRejectedText)) {
                lastRejectedText = trimmed;
                runOnUiThread(() -> status.setText(
                        "扫到的不是 2FA 二维码，请对准 otpauth 二维码，或点取消扫描"));
            }
        } catch (RuntimeException ignored) {
            // A single bad frame must not kill scanning.
        } finally {
            if (image != null) image.close();
        }
    }

    private String decode(Image image) {
        Image.Plane plane = image.getPlanes()[0];
        ByteBuffer buffer = plane.getBuffer();
        int width = image.getWidth();
        int height = image.getHeight();
        int rowStride = plane.getRowStride();
        int pixelStride = plane.getPixelStride();
        byte[] data;
        if (pixelStride == 1 && rowStride == width) {
            data = new byte[buffer.remaining()];
            buffer.get(data);
        } else {
            data = new byte[width * height];
            byte[] row = new byte[rowStride];
            for (int y = 0; y < height; y++) {
                buffer.position(y * rowStride);
                int length = Math.min(rowStride, buffer.remaining());
                buffer.get(row, 0, length);
                if (pixelStride == 1) {
                    System.arraycopy(row, 0, data, y * width, width);
                } else {
                    for (int x = 0; x < width; x++) {
                        data[y * width + x] = row[x * pixelStride];
                    }
                }
            }
        }
        PlanarYUVLuminanceSource source = new PlanarYUVLuminanceSource(
                data, width, height, 0, 0, width, height, false);
        BinaryBitmap bitmap = new BinaryBitmap(new HybridBinarizer(source));
        try {
            Result result = reader.decodeWithState(bitmap);
            return result == null ? null : result.getText();
        } catch (Exception e) {
            return null;
        } finally {
            reader.reset();
        }
    }

    private void closeCamera() {
        if (session != null) {
            session.close();
            session = null;
        }
        if (camera != null) {
            camera.close();
            camera = null;
        }
        if (imageReader != null) {
            imageReader.close();
            imageReader = null;
        }
    }
}
