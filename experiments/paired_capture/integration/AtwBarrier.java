package dev.workbench.capture;

import java.io.StringReader;
import java.util.regex.Pattern;
import javax.xml.parsers.SAXParserFactory;
import org.xml.sax.Attributes;
import org.xml.sax.InputSource;
import org.xml.sax.SAXException;
import org.xml.sax.helpers.DefaultHandler;

/** The read-only screen gate. No controller, locators or dispatch decisions. */
final class AtwBarrier extends DefaultHandler {
    // Match workbench.blind.screen._interpret. A link to sign in in the body is
    // never an interaction permit, but is not itself a blocking sign-in page.
    private static final int IGNORE_CASE = Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE;
    private static final Pattern HEADING =
            Pattern.compile("(?:^|[_/])(?:title|heading|header)$");
    private static final Pattern AUTH = Pattern.compile(
            "登录|登陆|注册|验证码|人机验证|授权|权限申请|身份验证|密码|"
            + "(?<![\\p{L}\\p{N}_])(?:log ?in|sign ?in|sign ?up|otp|captcha|password|permission"
            + "|authorize|verification code)(?![\\p{L}\\p{N}_])", IGNORE_CASE);
    private static final Pattern PROMPT = Pattern.compile(
            "请先登录|需要登录|请输入验证码|输入密码|登录后继续|请授予|申请权限|"
            + "sign in to continue|enter (?:the )?code", IGNORE_CASE);

    private final String target;
    private final StringBuilder labels = new StringBuilder();
    private int depth;
    private int hidden;
    private int nodes;
    private boolean visibleOwner;

    private AtwBarrier(String target) {
        this.target = target;
    }

    static boolean allows(String target, String xml) {
        if (target == null || target.isEmpty() || xml == null || xml.isEmpty()
                || xml.length() > PairedCapture.XML_LIMIT || xml.contains("<!")) return false;
        try {
            AtwBarrier gate = new AtwBarrier(target);
            SAXParserFactory factory = SAXParserFactory.newInstance();
            factory.setNamespaceAware(true);
            factory.newSAXParser().parse(new InputSource(new StringReader(xml)), gate);
            return gate.visibleOwner && gate.depth == 0 && !PROMPT.matcher(gate.labels).find();
        } catch (Exception ignored) {
            // Parsing errors can contain a label. Never return or log them.
            return false;
        }
    }

    @Override public InputSource resolveEntity(String name, String system) throws SAXException {
        throw new SAXException("unsupported hierarchy");
    }

    private static boolean space(char ch) {
        return Character.isSpaceChar(ch) || Character.isWhitespace(ch) || ch == 0x85;
    }

    private void append(String value, boolean heading) throws SAXException {
        if (value == null) return;
        int start = 0;
        int end = value.length();
        while (start < end && space(value.charAt(start))) start++;
        while (start < end && space(value.charAt(end - 1))) end--;
        if (start == end) return;
        if (heading && AUTH.matcher(value).find()) throw new SAXException("blocked");
        if (labels.length() != 0) labels.append(' ');
        labels.append(value, start, end);
    }

    @Override public void startElement(String ns, String local, String tag, Attributes attributes)
            throws SAXException {
        String pkg = attributes.getValue("", "package");
        if (!ns.isEmpty() || ++depth > 256 || ++nodes > 50_000
                || (depth == 1 && (!"hierarchy".equals(local) || (pkg != null && !target.equals(pkg))))
                || (depth > 1 && !target.equals(pkg))
                || "true".equalsIgnoreCase(attributes.getValue("", "password"))) {
            throw new SAXException("unverified source");
        }
        if (hidden != 0) return;
        if ("false".equals(attributes.getValue("", "displayed"))) {
            hidden = depth;
            return;
        }
        if (pkg == null) return;
        if (depth > 1) visibleOwner = true;
        String id = attributes.getValue("", "resource-id");
        boolean heading = id != null && HEADING.matcher(id).find()
                && !"true".equals(attributes.getValue("", "clickable"));
        append(attributes.getValue("", "text"), heading);
        append(attributes.getValue("", "content-desc"), heading);
    }

    @Override public void characters(char[] text, int start, int length) throws SAXException {
        for (int i = start; i < start + length; ++i) {
            if (!space(text[i])) throw new SAXException("unexpected character data");
        }
    }

    @Override public void endElement(String ns, String local, String tag) {
        if (depth == hidden) hidden = 0;
        --depth;
    }
}
