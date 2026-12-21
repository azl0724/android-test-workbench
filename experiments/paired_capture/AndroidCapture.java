package dev.workbench.capture;

import android.app.UiAutomation;
import android.graphics.Bitmap;
import android.os.SystemClock;
import android.util.Base64;
import android.view.accessibility.AccessibilityNodeInfo;
import java.io.ByteArrayOutputStream;
import java.util.HashMap;

/** In-process adapter for an existing test session. No endpoint or session creation. */
final class AndroidCapture implements PairedCapture.Reader<Bitmap> {
    private final UiAutomation automation;

    private AndroidCapture(UiAutomation automation) {
        this.automation = automation;
    }

    static HashMap<String, Object> capture(UiAutomation automation, String expectedPackage,
                                          String requestId, PairedCapture.Session session) {
        return PairedCapture.capture(expectedPackage, requestId, session,
                                     new AndroidCapture(automation));
    }

    @Override public long nanos() {
        return SystemClock.elapsedRealtimeNanos();
    }

    @SuppressWarnings("deprecation")
    @Override public String foreground() {
        AccessibilityNodeInfo root = automation.getRootInActiveWindow();
        if (root == null) return null;
        try {
            if (!root.refresh()) return null;
            CharSequence current = root.getPackageName();
            return current == null ? null : current.toString();
        } finally {
            root.recycle();
        }
    }

    @Override public Bitmap snapshot() {
        return automation.takeScreenshot();
    }

    @Override public void release(Bitmap image) {
        image.recycle();
    }

    @Override public String pngBase64(Bitmap image) {
        if ((long) image.getWidth() * image.getHeight() > 16_777_216L) {
            throw new PairedCapture.Rejected();
        }
        BoundedPng output = new BoundedPng();
        if (!image.compress(Bitmap.CompressFormat.PNG, 100, output)) {
            throw new PairedCapture.Rejected();
        }
        return output.encoded();
    }

    private static final class BoundedPng extends ByteArrayOutputStream {
        private boolean overflow;

        private void reserve(int size) {
            if (overflow || size < 0 || size > PairedCapture.PNG_LIMIT - count) {
                overflow = true;
                throw new PairedCapture.Rejected();
            }
        }

        @Override public synchronized void write(byte[] data, int offset, int length) {
            reserve(length);
            super.write(data, offset, length);
        }

        @Override public synchronized void write(int value) {
            reserve(1);
            super.write(value);
        }

        synchronized String encoded() {
            if (overflow || count == 0) throw new PairedCapture.Rejected();
            return Base64.encodeToString(buf, 0, count, Base64.NO_WRAP);
        }
    }
}
