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
    private volatile boolean closed;

    public ObservationAttempt(Context context, long localDeadlineNanos) {
        this.context = context.getApplicationContext();
        end = localDeadlineNanos;
        require(this.context != null && SystemClock.elapsedRealtimeNanos() < end);
    }

    public Map<String,Object> inventory(String challenge, long remainingNanos) {
        long start = SystemClock.elapsedRealtimeNanos();
        return inventoryUntil(challenge, start + Math.min(Math.max(0, remainingNanos), end - start),
                () -> !closed);
    }

    public Map<String,Object> inventoryUntil(String challenge, long cutoff,
                                              java.util.function.BooleanSupplier live) {
        try {
            long start = SystemClock.elapsedRealtimeNanos();
            require(!closed && cutoff <= end && cutoff > start && cutoff - start <= 15000000000L);
            pair.begin(challenge);
            Map<String,Object> batch = FixedHelperInventory.readUntil(context, challenge, cutoff,
                    () -> !closed && live.getAsBoolean());
            pair.finish(challenge, batch);
            require(!closed && live.getAsBoolean() && SystemClock.elapsedRealtimeNanos() < cutoff);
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
