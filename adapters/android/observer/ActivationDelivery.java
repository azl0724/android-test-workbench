package workbench.runner;

import android.os.CancellationSignal;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Map;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
import static workbench.runner.PeerWire.*;

/** One authenticated inventory message, not a credential or a public IPC.
 * The owner supplies the original attempt, request and a dedicated lease
 * cancellation signal before asking the host to commit. Neither that state
 * nor the local elapsed-realtime cutoff may be learned from the message.
 */
final class ActivationDelivery implements AutoCloseable {
    private final ObserverApplication.Attempt attempt;
    private final ObserverApplication.Attempt.Ingress ingress;
    private final CancellationSignal withdrawal;
    private final long cutoff;
    private final byte[] expected = new byte[32];
    private final AtomicBoolean spent = new AtomicBoolean();
    private byte[] next;
    private Observation before, after;
    private boolean closed;
    private String secondChallenge;
    private ObserverService.Binding selected;
    private final AtomicBoolean deletion = new AtomicBoolean();

    ActivationDelivery(ObserverApplication.Attempt reserved, String challenge,
                       long localCutoff, CancellationSignal leaseWithdrawal) {
        require(reserved != null && leaseWithdrawal != null);
        attempt = reserved;
        withdrawal = leaseWithdrawal;
        cutoff = localCutoff;
        ingress = attempt.receiveUntil(challenge, cutoff);
        try {
            for (int i = 0; i < expected.length; ++i)
                expected[i] = (byte)Integer.parseInt(challenge.substring(2*i, 2*i+2), 16);
            // Android also invokes this listener for an already lost lease.
            // Keep it installed across both inventory reads and runner use.
            withdrawal.setOnCancelListener(this::close);
            current();
        } catch (RuntimeException | Error failure) {
            close();
            throw failure;
        }
    }

    private void current() {
        require(!withdrawal.isCanceled() && now() < cutoff);
    }

    // Retain the actual immutable local map for Binding.takeRunnerArguments.
    // Only the fixed projection crosses the authenticated channel.
    static final class Observation {
        final Map<String,Object> batch;
        private final byte[] wire;

        private static void digest(ByteBuffer out, Object value) {
            require(value instanceof String && ((String)value).matches("[0-9a-f]{64}"));
            String hex = (String)value;
            for (int i = 0; i < 64; i += 2)
                out.put((byte)Integer.parseInt(hex.substring(i, i+2), 16));
        }

        Observation(Map<String,Object> batch, boolean second, byte[] previous) {
            this.batch = batch;
            require(previous.length == 32 && batch.size() == 2);
            ByteBuffer out = ByteBuffer.allocate(69 + 3*72);
            out.putInt(0x57424f31).put((byte)(second ? 2 : 1)).put(previous);
            digest(out, batch.get("challenge"));
            Map<?,?> rows = (Map<?,?>)batch.get("components");
            require(rows.size() == 3);
            for (String name : new String[]{SERVER, SERVER+".test", "io.appium.settings"}) {
                Map<?,?> row = (Map<?,?>)rows.get(name);
                long version = (Long)row.get("version_code");
                List<?> apks = (List<?>)row.get("installed_apk_sha256s");
                require(row.size() == 3 && version >= 0 && apks.size() == 1);
                out.putLong(version);
                digest(out, row.get("signer_sha256"));
                digest(out, apks.get(0));
            }
            wire = out.array();
        }

        ByteBuffer record() { return ByteBuffer.wrap(wire).asReadOnlyBuffer(); }
    }

    // Called on the worker only at an authenticated record boundary, never
    // on EOF. No lock across verification, binding or PackageManager I/O.
    Observation deliver(ByteBuffer message) throws IOException, GeneralSecurityException {
        require(spent.compareAndSet(false, true));
        byte[] record = null;
        try {
            current();
            require(message != null && message.remaining() >= 109 && message.remaining() <= 1132);
            record = new byte[message.remaining()];
            message.slice().get(record);
            ByteBuffer data = ByteBuffer.wrap(record);
            require(data.getInt() == 0x57424931); // WBI1
            byte[] challenge = new byte[32];
            data.get(challenge);
            require(MessageDigest.isEqual(challenge, expected) && data.getShort() == data.remaining());
            current();
            ingress.write(data);
            current();
            MessageDigest sha = MessageDigest.getInstance("SHA-256");
            Observation first = new Observation(ingress.finish(), false, sha.digest(record));
            byte[] link = sha.digest(first.wire);
            synchronized (this) {
                current();
                require(!closed);
                before = first;
                next = link;
                return first;
            }
        } catch (IOException | GeneralSecurityException | RuntimeException | Error primary) {
            try { close(); }
            catch (RuntimeException cleanup) {
                if (cleanup != primary) primary.addSuppressed(cleanup);
            }
            throw primary;
        } finally {
            if (record != null) Arrays.fill(record, (byte)0);
        }
    }

    Observation second(String challenge, long localCutoff)
            throws IOException, GeneralSecurityException {
        byte[] link;
        synchronized (this) {
            require(!closed && next != null);
            link = next;
            next = null;
        }
        try {
            current();
            require(localCutoff <= cutoff && now() < localCutoff);
            Observation result = new Observation(attempt.secondUntil(challenge, localCutoff), true, link);
            synchronized (this) {
                current();
                require(!closed && before != null && now() < localCutoff);
                secondChallenge = challenge;
                after = result;
                return result;
            }
        } catch (IOException | GeneralSecurityException | RuntimeException | Error primary) {
            try { close(); }
            catch (RuntimeException cleanup) {
                if (cleanup != primary) primary.addSuppressed(cleanup);
            }
            throw primary;
        }
    }

    // A local handoff of the actual sample references, not launch approval.
    // Never infer a grant from two WBO1 records. Only the independently
    // authorized worker may consume this pair after both grants are checked.
    synchronized ObserverService.Binding takeObserved(Observation first, Observation second) {
        current();
        require(!closed && before != null && after != null && first == before && second == after);
        before = after = null;
        ObserverService.Binding bound = attempt.observed();
        current();
        selected = bound;
        return bound;
    }

    void releaseBinding() {
        close();
        require(attempt.unbound());
    }

    synchronized ObserverService.Binding bound() {
        require(!closed && selected != null && !withdrawal.isCanceled());
        return selected;
    }

    // Owner-local only. Generation and session are from the already
    // authenticated launch and creation, never inferred from the receipt.
    static byte[] deletionFrame(String challenge, String generation, String session)
            throws GeneralSecurityException {
        require(challenge.matches("[a-f0-9]{64}") && generation.length() > 0
                && generation.length() <= 128 && session.matches("[A-Za-z0-9_-]{1,128}"));
        ByteBuffer frame = ByteBuffer.allocate(69 + session.length());
        frame.putInt(0x57424431);
        Observation.digest(frame, challenge);
        frame.put(MessageDigest.getInstance("SHA-256").digest(
                generation.getBytes(java.nio.charset.StandardCharsets.UTF_8)));
        frame.put((byte)session.length()).put(session.getBytes(java.nio.charset.StandardCharsets.US_ASCII));
        return frame.array();
    }

    byte[] receivedDelete(android.os.Bundle original, String generation, String session, byte[] wire)
            throws GeneralSecurityException {
        ObserverService.Binding owner;
        byte[] expectedFrame;
        synchronized (this) {
            require(!closed && selected != null && !withdrawal.isCanceled()
                    && deletion.compareAndSet(false, true));
            owner = selected;
            expectedFrame = deletionFrame(secondChallenge, generation, session);
            require(MessageDigest.isEqual(expectedFrame, wire));
        }
        // The binding enforces the original lease cutoff, not the shorter
        // inventory cutoff. Do not hold the delivery monitor across Binder.
        owner.deletedReply(original, session);
        synchronized (this) {
            require(!closed && !withdrawal.isCanceled());
            return ByteBuffer.allocate(36).putInt(0x57424132)
                    .put(MessageDigest.getInstance("SHA-256").digest(expectedFrame)).array();
        }
    }

    @Override public void close() {
        synchronized (this) {
            closed = true;
            before = after = null;
            next = null;
            spent.set(true);
        }
        attempt.close();
    }
}
