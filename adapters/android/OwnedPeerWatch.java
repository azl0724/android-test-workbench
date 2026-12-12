package workbench.diagnostics;

import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Binder;
import android.os.Build;
import android.os.IBinder;
import android.os.Process;
import android.os.SystemClock;
import android.os.UserHandle;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import static workbench.diagnostics.HelperSample.require;

/** Additional lifetime witness, never an owner or a source of stop permission.
 * The existing trusted launch boundary must already possess the remote
 * process-lifetime binder for this exact instance. No service is registered.
 */
public final class OwnedPeerWatch implements AutoCloseable {
    private final IBinder token;
    private final String challenge;
    private final long opened;
    private long started, deleted, dead;
    private boolean closed;
    private final IBinder.DeathRecipient recipient = this::onDeath;

    private OwnedPeerWatch(IBinder token, String challenge) {
        this.token = token;
        this.challenge = challenge;
        opened = SystemClock.elapsedRealtimeNanos();
    }

    /** Called synchronously in the authenticated owner's launch callback.
     * Caller UID and token liveness are additional vetoes, not provenance. */
    public static OwnedPeerWatch arm(Context context, IBinder owned, String challenge,
                                     long end) {
        try {
            require(Build.VERSION.SDK_INT >= 29 && SystemClock.elapsedRealtimeNanos() < end
                    && owned != null && !(owned instanceof Binder)
                    && Process.myUserHandle().equals(UserHandle.getUserHandleForUid(0))
                    && challenge != null && challenge.matches("[0-9a-f]{64}")
                    && Binder.getCallingPid() > 0 && Binder.getCallingPid() != Process.myPid());
            int caller = Binder.getCallingUidOrThrow();
            require(SystemClock.elapsedRealtimeNanos() < end);
            PackageManager packages = context.getPackageManager();
            require(SystemClock.elapsedRealtimeNanos() < end
                    && caller == packages.getPackageUid("io.appium.uiautomator2.server", 0)
                    && SystemClock.elapsedRealtimeNanos() < end);
            OwnedPeerWatch watch = new OwnedPeerWatch(owned, challenge);
            require(SystemClock.elapsedRealtimeNanos() < end);
            owned.linkToDeath(watch.recipient, 0);
            try {
                require(owned.isBinderAlive() && SystemClock.elapsedRealtimeNanos() < end);
                return watch;
            } catch (RuntimeException failure) {
                watch.close();
                throw failure;
            }
        } catch (Exception unavailable) {
            throw new IllegalStateException("peer_watch_unconfirmed");
        }
    }

    private synchronized void onDeath() {
        if (!closed && dead == 0) dead = SystemClock.elapsedRealtimeNanos();
    }

    /** The independent observer calls this at the actual inner POST reply. */
    public synchronized Map<String,Object> started(IBinder instance, long end) {
        require(!closed && instance == token && started == 0 && dead == 0 && token.isBinderAlive());
        long now = SystemClock.elapsedRealtimeNanos();
        require(opened < now && now < end);
        started = now;
        return snapshot();
    }

    /** Record the observed peer deletion, never the outer cleanup intent. */
    public synchronized void deleted(IBinder instance, long end) {
        require(!closed && instance == token && started > 0 && deleted == 0
                && dead == 0 && token.isBinderAlive());
        long now = SystemClock.elapsedRealtimeNanos();
        require(started < now && now < end);
        deleted = now;
    }

    /** Death of the exact remote object is necessary but not sufficient:
     * the separate instrumentation exit and both helper terminals still apply. */
    public synchronized Map<String,Object> terminal(IBinder instance, long end) {
        // Compare to the object subscribed at arm, not another caller-supplied
        // event. Consume under the same monitor as the death callback.
        require(!closed && instance == token && deleted > started && dead > deleted && !token.isBinderAlive()
                && SystemClock.elapsedRealtimeNanos() < end);
        closed = true;
        return snapshot();
    }

    private Map<String,Object> snapshot() {
        Map<String,Object> fields = new LinkedHashMap<>();
        fields.put("challenge", challenge);
        fields.put("opened", opened);
        fields.put("started", started);
        if (dead != 0) {
            fields.put("deleted", deleted);
            fields.put("dead", dead);
        }
        return Collections.unmodifiableMap(fields);
    }

    @Override public void close() {
        synchronized (this) {
            if (closed) return;
            closed = true;
        }
        token.unlinkToDeath(recipient, 0);
    }
}
