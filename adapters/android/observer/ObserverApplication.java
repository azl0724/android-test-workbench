package workbench.runner;

import android.app.Application;
import android.os.Looper;
import java.io.IOException;
import java.security.GeneralSecurityException;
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

    static final class Attempt implements AutoCloseable {
        private final ObserverActivation activation;
        private final long end;
        private ObserverService.Binding binding;
        private int reads;
        private boolean reading, closed;

        private Attempt(ObserverActivation activation, long end) {
            this.activation = activation;
            this.end = end;
        }

        // No caller can install a Binding. The first sample is taken only
        // through the exact service acquired after signature verification.
        Map<String,Object> inventory(byte[] firstFrame, String challenge, long budget)
                throws IOException, GeneralSecurityException {
            final long start = now();
            final long cutoff;
            final ObserverService.Binding prior;
            synchronized (this) {
                require(!closed && !reading && reads < 2 && (reads == 0) == (firstFrame != null)
                        && Looper.myLooper() != Looper.getMainLooper() && start < end && budget > 0);
                cutoff = start + Math.min(end - start, budget);
                prior = binding;
                reading = true;
            }
            try {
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
        synchronized ObserverService.Binding observed() {
            require(!closed && reads == 2 && !reading && binding != null && now() < end);
            return binding;
        }

        @Override public void close() {
            synchronized (this) {
                if (closed) return;
                closed = true;
                binding = null;
            }
            activation.close();
        }
    }
}
