package workbench.diagnostics;

import android.content.Context;
import android.os.IBinder;
import android.os.SystemClock;
import java.util.Map;
import static workbench.diagnostics.HelperSample.require;

/** Review-only Android library. One instance per already authenticated ticket
 * in the observing process. No component, IPC registration or authority.
 */
public final class ObservationAttempt implements AutoCloseable {
    private final Context context;
    private final InventoryPair pair = new InventoryPair();
    private final long end;
    private OwnedPeerWatch watch;
    private boolean closed;

    public ObservationAttempt(Context context, long localDeadlineNanos) {
        this.context = context.getApplicationContext();
        end = localDeadlineNanos;
        require(this.context != null && SystemClock.elapsedRealtimeNanos() < end);
    }

    public Map<String,Object> inventory(String challenge, long remainingNanos) {
        try {
            pair.begin(challenge);
            long budget = Math.min(remainingNanos, end - SystemClock.elapsedRealtimeNanos());
            Map<String,Object> batch = FixedHelperInventory.readBound(context, challenge, budget);
            require(SystemClock.elapsedRealtimeNanos() < end);
            pair.finish(challenge, batch);
            return batch;
        } catch (RuntimeException failure) {
            close();
            throw new IllegalStateException("helper_inventory_unconfirmed");
        }
    }

    /** Only within a previously authenticated synchronous transaction from
     * the exact owned instance. This library does not create that transaction. */
    public synchronized void arm(IBinder owned) {
        require(!closed && watch == null);
        watch = OwnedPeerWatch.arm(context, owned, pair.consume(), end);
    }

    public synchronized Map<String,Object> started(IBinder owned) {
        require(!closed && watch != null);
        try {
            return watch.started(owned, end);
        } catch (RuntimeException failure) {
            close();
            throw failure;
        }
    }

    public synchronized void deleted(IBinder owned) {
        require(!closed && watch != null);
        try {
            watch.deleted(owned, end);
        } catch (RuntimeException failure) {
            close();
            throw failure;
        }
    }

    public synchronized Map<String,Object> terminal(IBinder owned) {
        require(!closed && watch != null);
        try {
            return watch.terminal(owned, end);
        } finally {
            close();
        }
    }

    @Override public synchronized void close() {
        if (closed) return;
        closed = true;
        pair.close();
        if (watch != null) watch.close();
    }
}
