package dev.workbench.capture;

import android.graphics.Point;
import android.os.SystemClock;
import android.util.Base64;
import android.view.Display;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import io.appium.uiautomator2.core.AccessibilityNodeInfoDumper;
import io.appium.uiautomator2.core.UiAutomatorBridge;
import io.appium.uiautomator2.handler.request.SafeRequestHandler;
import io.appium.uiautomator2.http.AppiumResponse;
import io.appium.uiautomator2.http.IHttpRequest;
import io.appium.uiautomator2.http.IHttpResponse;
import io.appium.uiautomator2.model.AppiumUIA2Driver;
import io.appium.uiautomator2.model.Session;
import io.appium.uiautomator2.model.api.server.ResponseModel;
import io.appium.uiautomator2.model.internal.CustomUiDevice;
import io.appium.uiautomator2.model.settings.CompressedLayoutHierarchy;
import io.appium.uiautomator2.model.settings.Settings;
import io.appium.uiautomator2.model.settings.SnapshotMaxDepth;

import static io.appium.uiautomator2.utils.AXWindowHelpers.resetAccessibilityCache;
import static io.appium.uiautomator2.utils.Attribute.xmlExposableAttributes;
import static io.appium.uiautomator2.utils.ModelUtils.toJsonString;

/** Read exactly one pair inside the session that owns this UiAutomator2 request. */
public final class AtwPair extends SafeRequestHandler {
    private static final String ROUTE = "/session/:sessionId/appium/atw_pair";
    private static final Pattern BODY = Pattern.compile(
            "[ \\t\\r\\n]*\\{[ \\t\\r\\n]*\"request_id\"[ \\t\\r\\n]*:[ \\t\\r\\n]*"
            + "\"([0-9a-f]{32})\"[ \\t\\r\\n]*\\}[ \\t\\r\\n]*");
    private static final long LIMIT_NS = 90_000_000_000L;
    private final Set<String> issued = new HashSet<>();
    private String owner;

    public AtwPair(String route) {
        super(route);
        if (!ROUTE.equals(route)) throw new IllegalArgumentException("unexpected capture route");
    }

    private synchronized void consume(Session current, String requestId) {
        require(current == AppiumUIA2Driver.getInstance().getSession());
        if (!current.getSessionId().equals(owner)) {
            owner = current.getSessionId();
            issued.clear();
        }
        // Never keep images or responses for replay. Charge a failed attempt too.
        require(issued.size() < 4096 && issued.add(requestId));
    }

    @Override protected AppiumResponse safeHandle(IHttpRequest request) {
        String id = getSessionId(request);
        try {
            require("POST".equals(request.method()) && id != null
                    && ("/session/" + id + "/appium/atw_pair").equals(request.uri()));
            String body = request.body();
            require(body != null && body.length() <= 256);
            Matcher fields = BODY.matcher(body);
            require(fields.matches());
            String requestId = fields.group(1);
            Session current = AppiumUIA2Driver.getInstance().getSessionOrThrow();
            require(id.equals(current.getSessionId()));
            BoundSession session = new BoundSession(current);
            session.checkActive();
            consume(current, requestId);
            HashMap<String, Object> data = AndroidCapture.capture(
                    CustomUiDevice.getInstance().getUiAutomation(),
                    session.boundPackage(), requestId, session);
            session.checkActive();
            session.requireNativeSize((String) data.get("image"));
            return new PrivateResponse(id, data);
        } catch (Exception ignored) {
            // Keep driver, SAX and image encoder diagnostics on neither side of the wire.
            return new PrivateResponse(id, null);
        }
    }

    private static void require(boolean condition) {
        if (!condition) throw new PairedCapture.Rejected();
    }

    private static final class BoundSession implements PairedCapture.Session {
        private final Session active;
        private final String target;
        private final long start = SystemClock.elapsedRealtimeNanos();
        private final Point size = new Point();

        @SuppressWarnings("deprecation")
        BoundSession(Session active) {
            this.active = active;
            Object pkg = active.getCapabilities().get("appPackage");
            require(pkg instanceof String && !((String) pkg).isEmpty());
            target = (String) pkg;
            Display display = UiAutomatorBridge.getInstance().getCurrentDisplay();
            require(display != null && display.getDisplayId() == Display.DEFAULT_DISPLAY);
            display.getRealSize(size);
            require(size.x > 0 && size.y > 0);
        }

        @Override public String boundPackage() { return target; }

        @Override public void checkActive() {
            long elapsed = SystemClock.elapsedRealtimeNanos() - start;
            require(!Thread.currentThread().isInterrupted() && elapsed >= 0 && elapsed <= LIMIT_NS
                    && AppiumUIA2Driver.getInstance().getSession() == active
                    && target.equals(active.getCapabilities().get("appPackage"))
                    && UiAutomatorBridge.getInstance().getCurrentDisplayId() == Display.DEFAULT_DISPLAY
                    && !Settings.get(CompressedLayoutHierarchy.class).getValue()
                    && Settings.get(SnapshotMaxDepth.class).getValue()
                        >= Settings.get(SnapshotMaxDepth.class).getDefaultValue());
        }

        @Override public String freshSource() {
            checkActive();
            resetAccessibilityCache(true);
            checkActive();
            return new AccessibilityNodeInfoDumper(null, xmlExposableAttributes()).dumpToXml();
        }

        @Override public boolean allows(String xml) {
            return AtwBarrier.allows(target, xml);
        }

        void requireNativeSize(String encoded) {
            // Read IHDR without allocating another full-resolution image.
            ByteBuffer header = ByteBuffer.wrap(Base64.decode(encoded.substring(0, 32), Base64.NO_WRAP));
            require(header.getInt(16) == size.x && header.getInt(20) == size.y);
        }
    }

    /** Stock AppiumResponse logs the first 300 output characters, including source content. */
    private static final class PrivateResponse extends AppiumResponse {
        private final String id;
        private static final String ERROR =
                "{\"value\":{\"error\":\"unknown error\",\"message\":\"capture rejected\",\"stacktrace\":\"\"}}";

        PrivateResponse(String id, HashMap<String, Object> data) {
            super(id, data == null ? new PairedCapture.Rejected() : data);
            this.id = id;
        }

        @Override public void renderTo(IHttpResponse response) {
            response.setContentType("application/json");
            response.setEncoding(StandardCharsets.UTF_8);
            String body;
            try {
                body = getValue() instanceof Throwable ? null
                        : toJsonString(new ResponseModel(getValue(), id));
            } catch (Exception ignored) {
                body = null;
            }
            response.setStatus(body == null ? 500 : 200);
            response.setContent(body == null ? ERROR : body);
        }
    }
}
