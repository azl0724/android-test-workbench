package dev.workbench.capture;

import java.util.HashMap;
import java.util.Set;

/** Synthetic readers only. Run directly under the JDK without an Android device. */
public final class PairedCaptureTest {
    private static final String TARGET = "org.example.demo";
    private static final String ID = "0123456789abcdef0123456789abcdef";
    private static final String PAGE =
            "<hierarchy><node package=\"org.example.demo\" bounds=\"[1,1][3,3]\"/></hierarchy>";
    private static final String FOREIGN = PAGE.replace(TARGET, "org.example.other");
    private static final String BLOCKED = PAGE.replace("bounds=", "text=\"barrier\" bounds=");
    private static int tests;

    private static void check(boolean value) {
        if (!value) throw new AssertionError("unexpected capture outcome");
    }

    private static final class Fake implements PairedCapture.Session, PairedCapture.Reader<Object> {
        String before = PAGE;
        String after = PAGE;
        String target = TARGET;
        String id = ID;
        int wrongFront;
        int fronts;
        int reads;
        int policies;
        int captures;
        int encodes;
        int releases;
        boolean failEncoding;
        boolean noBitmap;
        boolean revoke;
        boolean nested;
        long clock;
        long delay;
        long snapTime = 10_000_000;
        long encodeTime = 40_000_000_000L;
        final Object pixels = new Object();
        final StringBuilder trace = new StringBuilder();

        HashMap<String, Object> run() {
            return PairedCapture.capture(target, id, this, this);
        }

        @Override public String boundPackage() { return TARGET; }
        @Override public void checkActive() {
            if (revoke && captures > 0) throw new IllegalStateException("private-details");
        }
        @Override public String freshSource() {
            trace.append('X');
            clock += 5_000_000;
            return ++reads == 1 ? before : after;
        }
        @Override public boolean allows(String xml) {
            trace.append('A');
            ++policies;
            clock += delay;
            return !xml.contains("barrier");
        }
        @Override public long nanos() { return clock; }
        @Override public String foreground() {
            trace.append('F');
            return ++fronts == wrongFront ? "other" : TARGET;
        }
        @Override public Object snapshot() {
            trace.append('S');
            ++captures;
            clock += snapTime;
            if (nested) {
                // The first rejected attempt may not release the outer lock.
                for (int i = 0; i < 2; i++) {
                    Fake other = new Fake();
                    reject(other, 0);
                    check(other.reads == 0);
                }
            }
            return noBitmap ? null : pixels;
        }
        @Override public String pngBase64(Object image) {
            trace.append('E');
            check(image == pixels && policies == 2 && fronts == 4 && releases == 0);
            ++encodes;
            clock += encodeTime;
            if (failEncoding) throw new IllegalStateException("private-details");
            return "c3R1Yg=="; // Stub payload. PNG decoding belongs to the host tests.
        }
        @Override public void release(Object image) {
            trace.append('R');
            check(image == pixels);
            ++releases;
        }
    }

    private static void reject(Fake f, int captures) {
        try {
            f.run();
            throw new AssertionError("unexpected success");
        } catch (PairedCapture.Rejected e) {
            check(e.getCause() == null && !e.getMessage().contains("private-details"));
            check(f.captures == captures && f.releases == (f.noBitmap ? 0 : captures));
            check(f.encodes == (f.failEncoding || f.encodeTime > PairedCapture.ENCODE_NS
                    || f.encodeTime < 0 ? 1 : 0));
            ++tests;
        }
    }

    private static void accept(Fake f) {
        HashMap<String, Object> data = f.run();
        check(f.trace.toString().equals("FXAFSFXAFER"));
        check(data.keySet().equals(Set.of("schema", "request_id", "before", "after", "image",
                                          "interval_ms", "bitmap_ms", "encode_ms")));
        check(Integer.valueOf(1).equals(data.get("schema")) && ID.equals(data.get("request_id")));
        check(f.before.equals(data.get("before")) && f.after.equals(data.get("after")));
        check(Long.valueOf(15L).equals(data.get("interval_ms")));
        check(Long.valueOf(10L).equals(data.get("bitmap_ms")));
        check(Long.valueOf(f.encodeTime / 1_000_000L).equals(data.get("encode_ms")));
        check("c3R1Yg==".equals(data.get("image")));
        check(f.reads == 2 && f.captures == 1 && f.encodes == 1 && f.releases == 1);
        ++tests;
    }

    public static void main(String[] args) {
        Fake f = new Fake();
        f.nested = true;
        accept(f);
        // Device checks scope and barriers. Host checks normalized full states.
        f = new Fake();
        f.after = PAGE.replace("[1,1]", "[2,2]");
        accept(f);
        f = new Fake();
        f.after = PAGE.replace("bounds=", "text=\"changed\" bounds=");
        accept(f);

        for (int i = 1; i <= 4; i++) {
            f = new Fake();
            f.wrongFront = i;
            reject(f, i <= 2 ? 0 : 1);
        }
        for (String bad : new String[] {
                FOREIGN, PAGE.replace("package=", "unowned="), BLOCKED,
                PAGE.replace("bounds=", "password=\"true\" bounds="),
                "<hierarchy/>", "<hierarchy>", "<!DOCTYPE hierarchy>" + PAGE,
                PAGE.replace("</hierarchy>", "<node package=\"other\"/></hierarchy>"),
                PAGE.replace("bounds=", "text=\"" + "中".repeat(1_334_000) + "\" bounds=")}) {
            f = new Fake();
            f.before = bad;
            reject(f, 0);
            f = new Fake();
            f.after = bad;
            reject(f, 1);
        }
        for (String bad : new String[] {null, "", ID + "0", ID.toUpperCase()}) {
            f = new Fake();
            f.id = bad;
            reject(f, 0);
            check(f.fronts == 0);
        }
        f = new Fake();
        f.target = "org.example.other";
        reject(f, 0);
        check(f.fronts == 0);
        f = new Fake();
        f.noBitmap = true;
        reject(f, 1);
        f = new Fake();
        f.failEncoding = true;
        reject(f, 1);
        f = new Fake();
        f.revoke = true;
        reject(f, 1);
        check(f.reads == 1);
        f = new Fake();
        f.delay = PairedCapture.WINDOW_NS;
        reject(f, 0);
        f = new Fake();
        f.snapTime = PairedCapture.WINDOW_NS;
        reject(f, 1);
        f = new Fake();
        f.snapTime = -60_000_000;
        reject(f, 1);
        f = new Fake();
        f.encodeTime = -1;
        reject(f, 1);
        f = new Fake();
        f.encodeTime = PairedCapture.ENCODE_NS + 1;
        reject(f, 1);
        f = new Fake();
        f.encodeTime = PairedCapture.ENCODE_NS;
        accept(f);
        accept(new Fake());
        System.out.println("PairedCapture JVM checks passed: " + tests);
    }
}
