package workbench.runner;

import android.content.Context;
import android.os.Looper;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.PublicKey;
import java.security.spec.InvalidKeySpecException;
import java.security.spec.X509EncodedKeySpec;
import java.util.concurrent.TimeUnit;
import static workbench.runner.PeerWire.*;

/**
 * In-process owner of ONE independently reserved Android attempt. Never
 * construct from an inbound frame, Intent, Bundle or a host timestamp.
 * The enrolled owner must retain this object and close it on loss of its
 * authenticated lease channel, including during verification or bind.
 */
final class ObserverActivation implements AutoCloseable {
    private final Context app;
    private final byte[] expected;
    private final long end;
    private boolean spent, closed;
    private ObserverService.Binding binding;

    ObserverActivation(Context owner, byte[] reservedCommitments, long localEnd) {
        app = owner.getApplicationContext();
        long start = now();
        require(OBSERVER.equals(app.getPackageName()) && reservedCommitments != null
                && reservedCommitments.length == 64 && localEnd > start
                && localEnd - start <= TimeUnit.SECONDS.toNanos(30));
        expected = reservedCommitments.clone();
        end = localEnd;
    }

    // No caller-supplied key or lookup by alias. The independently approved
    // observer APK must seal the issuer's public SPKI. Absent in public builds.
    private PublicKey enrolled() throws IOException, GeneralSecurityException {
        byte[] der = new byte[8193];
        int used = 0;
        try (InputStream input = app.getAssets().open("workbench/issuer.spki")) {
            while (used < der.length) {
                int n = input.read(der, used, der.length - used);
                if (n < 0) break;
                require(n > 0);
                used += n;
            }
        }
        require(used > 0 && used < der.length);
        X509EncodedKeySpec spec = new X509EncodedKeySpec(java.util.Arrays.copyOf(der, used));
        PublicKey key;
        try { key = KeyFactory.getInstance("EC").generatePublic(spec); }
        catch (InvalidKeySpecException other) {
            key = KeyFactory.getInstance("RSA").generatePublic(spec);
        }
        require(MessageDigest.isEqual(key.getEncoded(), spec.getEncoded()));
        return key;
    }

    private static String hex(byte[] bytes, int offset) {
        StringBuilder result = new StringBuilder(64);
        for (int i = offset; i < offset + 32; ++i) {
            result.append(Character.forDigit((bytes[i] & 255) >>> 4, 16));
            result.append(Character.forDigit(bytes[i] & 15, 16));
        }
        return result.toString();
    }

    static byte[] extract(byte[] frame, byte[] expected) {
        require(frame != null && frame.length > 70 && frame.length <= 1094);
        ByteBuffer input = ByteBuffer.wrap(frame.clone());
        require(input.getInt() == 0x57425231); // WBR1
        byte[] commitments = new byte[64];
        input.get(commitments);
        require(MessageDigest.isEqual(commitments, expected)
                && input.getShort() == input.remaining());
        byte[] ack = new byte[input.remaining()];
        input.get(ack);
        return ack;
    }

    ObserverService.Binding accept(byte[] frame) throws IOException, GeneralSecurityException {
        return accept(frame, end);
    }

    ObserverService.Binding accept(byte[] frame, long cutoff) throws IOException, GeneralSecurityException {
        synchronized (this) {
            require(!closed && !spent && cutoff <= end && now() < cutoff
                    && Looper.myLooper() != Looper.getMainLooper());
            spent = true;
        }
        byte[] ack = extract(frame, expected);
        RedemptionProof.verify(enrolled(), hex(expected, 0), hex(expected, 32), ack);
        ObserverService.Binding opened = ObserverService.bindInventory(app, end, cutoff, candidate -> {
            synchronized (this) {
                require(!closed && binding == null && now() < cutoff);
                binding = candidate;
            }
        });
        synchronized (this) {
            if (!closed && binding == opened && now() < cutoff) return opened;
        }
        throw opened.failed(new IllegalStateException("handoff_unconfirmed"));
    }

    @Override public void close() {
        ObserverService.Binding current;
        synchronized (this) {
            closed = true;
            current = binding;
        }
        if (current != null) current.close();
    }
}
