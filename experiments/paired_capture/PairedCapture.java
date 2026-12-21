package dev.workbench.capture;

import java.io.StringReader;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Pattern;
import javax.xml.parsers.SAXParserFactory;
import org.xml.sax.Attributes;
import org.xml.sax.InputSource;
import org.xml.sax.SAXException;
import org.xml.sax.helpers.DefaultHandler;

/** One in-memory observation inside an already authorized test session. */
final class PairedCapture {
    private PairedCapture() {}

    // The caller must serialize all other driver commands for the entire call.
    private static final AtomicBoolean ACTIVE = new AtomicBoolean();
    static final int XML_LIMIT = 4_000_000;
    static final int PNG_LIMIT = 16 * 1024 * 1024;
    static final long WINDOW_NS = 30_000_000_000L;
    static final long ENCODE_NS = 90_000_000_000L;
    private static final Pattern TARGET =
            Pattern.compile("[A-Za-z][A-Za-z0-9_]*(?:[.][A-Za-z][A-Za-z0-9_]*)+");
    private static final Pattern REQUEST = Pattern.compile("[0-9a-f]{32}");

    /** Bound by the session owner, never supplied by a client as executable code. */
    interface Session {
        String boundPackage();
        void checkActive(); // Throw on loss of the lease, deadline, scope or cancellation.
        String freshSource(); // Reset accessibility caches, then read the full ordinary XML.
        boolean allows(String xml); // Mandatory local barrier policy for this session.
    }

    interface Reader<B> {
        long nanos();
        String foreground();
        B snapshot();
        String pngBase64(B image);
        void release(B image);
    }

    static final class Rejected extends RuntimeException {
        private static final long serialVersionUID = 1L;
        Rejected() { super("paired capture unavailable"); }
    }

    private static void require(boolean value) {
        if (!value) throw new Rejected();
    }

    private static void guard(Session session, String target) {
        session.checkActive();
        require(target.equals(session.boundPackage()));
    }

    private static void scope(Session session, String target, Reader<?> reader) {
        guard(session, target);
        require(target.equals(reader.foreground()));
        guard(session, target);
    }

    private static void checkSource(Session session, String target, String xml) throws Exception {
        require(xml != null && !xml.isEmpty() && xml.length() <= XML_LIMIT);
        require(xml.getBytes(StandardCharsets.UTF_8).length <= XML_LIMIT);
        // The stock source contains no DTD, entity definitions, comments or CDATA.
        // Reject those before constructing a parser. Never resolve external input.
        require(!xml.contains("<!"));
        SAXParserFactory factory = SAXParserFactory.newInstance();
        factory.setNamespaceAware(true);
        Owner owner = new Owner(target);
        factory.newSAXParser().parse(new InputSource(new StringReader(xml)), owner);
        require(owner.nodes > 1 && owner.depth == 0 && session.allows(xml));
    }

    private static final class Owner extends DefaultHandler {
        private final String target;
        int depth;
        int nodes;

        Owner(String target) { this.target = target; }

        @Override public InputSource resolveEntity(String name, String id) throws SAXException {
            throw new SAXException("unsupported source");
        }

        @Override public void startElement(String ns, String local, String tag, Attributes attrs) {
            require(ns.isEmpty() && ++depth <= 256 && ++nodes <= 50_000);
            String pkg = attrs.getValue("", "package");
            if (depth == 1) {
                require("hierarchy".equals(local) && (pkg == null || target.equals(pkg)));
            } else {
                require(target.equals(pkg));
            }
            require(!"true".equalsIgnoreCase(attrs.getValue("", "password")));
        }

        @Override public void endElement(String ns, String local, String tag) { --depth; }
    }

    static <B> HashMap<String, Object> capture(String target, String requestId,
                                               Session session, Reader<B> reader) {
        require(target != null && target.length() <= 255 && TARGET.matcher(target).matches());
        require(requestId != null && requestId.length() == 32 && REQUEST.matcher(requestId).matches());
        require(ACTIVE.compareAndSet(false, true));
        try {
            scope(session, target, reader);
            String before = session.freshSource();
            long start = reader.nanos();
            checkSource(session, target, before);
            scope(session, target, reader);
            long snapshotStart = reader.nanos();
            long delay = snapshotStart - start;
            require(delay >= 0 && delay < WINDOW_NS);
            B image = reader.snapshot();
            require(image != null);
            try {
                long bitmap = reader.nanos() - snapshotStart;
                require(bitmap >= 0 && bitmap <= WINDOW_NS - delay);
                scope(session, target, reader);
                String after = session.freshSource();
                long elapsed = reader.nanos() - start;
                require(elapsed >= delay + bitmap && elapsed <= WINDOW_NS);
                checkSource(session, target, after);
                scope(session, target, reader);

                // Transfer and PNG conversion are outside the measured sampling
                // window. Only the host can decide whether these states match.
                long encodeStart = reader.nanos();
                String encoded = reader.pngBase64(image);
                long encoding = reader.nanos() - encodeStart;
                require(encoding >= 0 && encoding <= ENCODE_NS);
                require(encoded != null && !encoded.isEmpty()
                        && encoded.length() <= 4 * ((PNG_LIMIT + 2) / 3));
                guard(session, target);
                HashMap<String, Object> data = new HashMap<>();
                data.put("schema", 1);
                data.put("request_id", requestId);
                data.put("before", before);
                data.put("after", after);
                data.put("image", encoded);
                data.put("interval_ms", elapsed / 1_000_000L);
                data.put("bitmap_ms", bitmap / 1_000_000L);
                data.put("encode_ms", encoding / 1_000_000L);
                return data;
            } finally {
                reader.release(image);
            }
        } catch (Exception ignored) {
            // Do not expose parser details, UI text or a driver exception.
            throw new Rejected();
        } finally {
            ACTIVE.set(false);
        }
    }
}
