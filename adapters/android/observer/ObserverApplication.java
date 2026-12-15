package workbench.runner;

import android.app.Application;
import android.os.CancellationSignal;
import android.os.Looper;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.ClosedChannelException;
import java.nio.channels.WritableByteChannel;
import java.security.GeneralSecurityException;
import java.util.Arrays;
import java.util.Map;
import static workbench.runner.PeerWire.*;

/**
 * Process-local inventory owner. No exported entry, startup work, IPC lookup
 * or activation from Application extras. One attempt per observer process.
 */
public final class ObserverApplication extends Application {
    private boolean started;
    private Attempt attempt;

    @Override public void onCreate() {
        super.onCreate();
        synchronized (this) {
            require(!started && getApplicationContext() == this && OBSERVER.equals(getPackageName()));
            started = true;
        }
    }

    // Called only on admission by the independently authenticated local
    // lease owner, BEFORE receiving WBR1. The owner must close on withdrawal
    // or channel loss. No reservation or authorization is read from WBR1.
    synchronized Attempt reserve(byte[] commitments, long localEnd) {
        require(started && attempt == null);
        attempt = new Attempt(new ObserverActivation(this, commitments, localEnd), localEnd);
        return attempt;
    }

    // In-process only. Called by the admitted lease worker after selection,
    // before pulling WBI1; neither the runner nor the message supplies scope.
    // Both samples share one original helper-verification deadline.
    ActivationDelivery openInventory(byte[] commitments, long leaseEnd, String challenge,
                                     long inventoryEnd, CancellationSignal withdrawal) {
        require(Looper.myLooper() != Looper.getMainLooper() && withdrawal != null
                && !withdrawal.isCanceled() && inventoryEnd <= leaseEnd);
        Attempt reserved = reserve(commitments, leaseEnd);
        try {
            return new ActivationDelivery(reserved, challenge, inventoryEnd, withdrawal);
        } catch (RuntimeException | Error primary) {
            try { reserved.close(); }
            catch (RuntimeException cleanup) {
                if (cleanup != primary) primary.addSuppressed(cleanup);
            }
            throw primary;
        }
    }

    static final class Attempt implements AutoCloseable {
        private final ObserverActivation activation;
        private final long end;
        private ObserverService.Binding binding;
        private Ingress ingress;
        private int reads;
        private boolean reading, closed;

        private Attempt(ObserverActivation activation, long end) {
            this.activation = activation;
            this.end = end;
        }

        private long deadline(String challenge, long budget) {
            long start = now();
            require(!closed && !reading && challenge != null && challenge.matches("[0-9a-f]{64}")
                    && start < end && budget > 0);
            return start + Math.min(end - start, Math.min(budget, 15000000000L));
        }

        // Reserve the receive side BEFORE the authenticated transport pulls
        // the host frame. No new deadline or challenge at end of message.
        synchronized Ingress receive(String challenge, long budget) {
            return receiveUntil(challenge, deadline(challenge, budget));
        }

        synchronized Ingress receiveUntil(String challenge, long cutoff) {
            long start = now();
            require(!closed && !reading && challenge != null && challenge.matches("[0-9a-f]{64}")
                    && start < cutoff && cutoff <= end && cutoff - start <= 15000000000L);
            require(reads == 0 && ingress == null);
            ingress = new Ingress(challenge, cutoff);
            return ingress;
        }

        final class Ingress implements WritableByteChannel {
            private final String challenge;
            private final long cutoff;
            private final ByteBuffer input = ByteBuffer.allocate(70 + 1024);

            private Ingress(String challenge, long cutoff) {
                this.challenge = challenge;
                this.cutoff = cutoff;
            }

            @Override public boolean isOpen() {
                synchronized (Attempt.this) { return ingress == this; }
            }

            @Override public int write(ByteBuffer src) throws ClosedChannelException {
                synchronized (Attempt.this) {
                    if (ingress != this) throw new ClosedChannelException();
                    try {
                        require(now() < cutoff && src != null && src.remaining() <= input.remaining());
                        int n = src.remaining();
                        input.put(src);
                        require(now() < cutoff);
                        return n;
                    } catch (RuntimeException | Error failure) {
                        close();
                        throw failure;
                    }
                }
            }

            // Only the authenticated message boundary commits. A transport
            // close (even after receiving a complete prefix) is an abort.
            Map<String,Object> finish() throws IOException, GeneralSecurityException {
                byte[] frame;
                synchronized (Attempt.this) {
                    require(ingress == this);
                    frame = Arrays.copyOf(input.array(), input.position());
                    detach();
                    reading = true;
                }
                try { return sample(null, frame, challenge, cutoff); }
                finally { Arrays.fill(frame, (byte)0); }
            }

            private void detach() {
                Arrays.fill(input.array(), (byte)0);
                ingress = null;
            }

            @Override public void close() {
                synchronized (Attempt.this) {
                    // While receiving there is no service binding to drain.
                    if (ingress == this) Attempt.this.close();
                }
            }
        }

        Map<String,Object> secondInventory(String challenge, long budget)
                throws IOException, GeneralSecurityException {
            long cutoff;
            synchronized (this) { cutoff = deadline(challenge, budget); }
            return secondUntil(challenge, cutoff);
        }

        Map<String,Object> secondUntil(String challenge, long cutoff)
                throws IOException, GeneralSecurityException {
            final ObserverService.Binding prior;
            synchronized (this) {
                require(reads == 1 && binding != null);
                require(cutoff <= deadline(challenge, 15000000000L) && now() < cutoff);
                prior = binding;
                reading = true;
            }
            return sample(prior, null, challenge, cutoff);
        }

        private Map<String,Object> sample(ObserverService.Binding prior, byte[] firstFrame,
                                           String challenge, long cutoff)
                throws IOException, GeneralSecurityException {
            try {
                require(Looper.myLooper() != Looper.getMainLooper() && now() < cutoff);
                ObserverService.Binding active = prior == null ? activation.accept(firstFrame, cutoff) : prior;
                Map<String,Object> batch = active.readUntil(challenge, cutoff);
                synchronized (this) {
                    require(!closed && now() < cutoff);
                    binding = active;
                    reads++;
                    reading = false;
                    return batch;
                }
            } catch (IOException | GeneralSecurityException | RuntimeException | Error primary) {
                try { close(); }
                catch (RuntimeException cleanup) {
                    if (cleanup != primary) primary.addSuppressed(cleanup);
                }
                throw primary;
            }
        }

        // The trusted worker must check both grants before using the
        // original immutable batches for takeRunnerArguments. No auto-launch.
        boolean unbound() { return activation.unbound(); }

        synchronized ObserverService.Binding observed() {
            require(!closed && reads == 2 && !reading && binding != null && now() < end);
            return binding;
        }

        @Override public void close() {
            synchronized (this) {
                if (closed) return;
                closed = true;
                if (ingress != null) ingress.detach();
                binding = null;
            }
            activation.close();
        }
    }
}
