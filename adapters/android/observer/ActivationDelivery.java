package workbench.runner;

import android.os.CancellationSignal;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Map;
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

    // Called on the worker only at an authenticated record boundary, never
    // on EOF. No lock across verification, binding or PackageManager I/O.
    Map<String,Object> deliver(ByteBuffer message) throws IOException, GeneralSecurityException {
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
            Map<String,Object> batch = ingress.finish();
            current();
            return batch;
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

    @Override public void close() {
        spent.set(true);
        attempt.close();
    }
}
