package workbench.diagnostics;

import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** Package-private projection. No issuer, transport, paths or static expected signatures in results. */
final class HelperSample {
    final String path;
    private final String name, signer;
    private final long version, updated;
    private final int uid;

    static void require(boolean match) {
        if (!match) throw new IllegalStateException("helper_inventory_unconfirmed");
    }

    static MessageDigest sha() {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("helper_digest_unavailable");
        }
    }

    static void monolithic(boolean multiple, boolean rotated, String[]... splits) {
        require(!multiple && !rotated);
        for (String[] list : splits) require(list == null || list.length == 0);
    }

    static String hex(byte[] bytes) {
        String alphabet = "0123456789abcdef";
        StringBuilder result = new StringBuilder();
        for (byte b : bytes) result.append(alphabet.charAt((b & 255) >>> 4)).append(alphabet.charAt(b & 15));
        return result.toString();
    }

    HelperSample(String name, String path, int uid, long version, long updated,
                 byte[] current, byte[] historical) {
        require(name != null && path != null && uid >= 0 && updated > 0 && version >= 0);
        require(current != null && current.length > 0 && Arrays.equals(current, historical));
        String[] parts = path.split("/", -1);
        String prefix = name + "-";
        require(parts.length == 6 && parts[0].isEmpty() && parts[1].equals("data")
                && parts[2].equals("app") && parts[3].matches("~~[A-Za-z0-9_=-]+")
                && parts[4].startsWith(prefix) && parts[4].substring(prefix.length()).matches("[A-Za-z0-9_=-]+")
                && parts[5].equals("base.apk"));
        this.name = name;
        this.path = path;
        this.uid = uid;
        this.version = version;
        this.updated = updated;
        signer = hex(sha().digest(current));
    }

    Map<String,Object> finish(HelperSample after, byte[] digest) {
        require(name.equals(after.name) && path.equals(after.path) && uid == after.uid
                && version == after.version && updated == after.updated
                && signer.equals(after.signer) && digest.length == 32);
        Map<String,Object> row = new LinkedHashMap<>();
        row.put("version_code", version);
        row.put("signer_sha256", signer);
        row.put("installed_apk_sha256s", Collections.singletonList(hex(digest)));
        return Collections.unmodifiableMap(row);
    }
}
