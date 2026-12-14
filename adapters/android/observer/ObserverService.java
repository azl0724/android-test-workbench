package workbench.runner;

import android.app.Service;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Binder;
import android.os.Bundle;
import android.os.IBinder;
import android.os.Looper;
import java.util.Map;
import workbench.diagnostics.RunnerRecipient;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import static workbench.runner.PeerWire.*;

/** Bound only, same process. No remote methods or acquisition of authority. */
public final class ObserverService extends Service {
    private final Local local = new Local();

    private static final class Local extends Binder {
        private Binding owner;
        private boolean destroyed;

        synchronized void claim(Binding binding) {
            require(!destroyed && owner == null);
            owner = binding;
        }

        void destroy() {
            Binding binding;
            synchronized (this) {
                destroyed = true;
                binding = owner;
            }
            if (binding != null) binding.retire();
        }
    }

    @Override public IBinder onBind(Intent intent) {
        return intent != null && new ComponentName(this, ObserverService.class).equals(intent.getComponent())
                && intent.getExtras() == null ? local : null;
    }

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        stopSelfResult(id);
        return START_NOT_STICKY;
    }

    @Override public void onDestroy() {
        try { local.destroy(); } finally { super.onDestroy(); }
    }

    // Internal worker entry for an already redeemed local owner, never an Intent API.
    // The caller must close on revocation and independently validate both batches.
    static Binding bindInventory(Context owner, long end) {
        return bindInventory(owner, end, binding -> {});
    }

    static Binding bindInventory(Context owner, long end,
                                 java.util.function.Consumer<Binding> register) {
        return bindInventory(owner, end, end, register);
    }

    static Binding bindInventory(Context owner, long end, long cutoff,
                                 java.util.function.Consumer<Binding> register) {
        require(cutoff <= end);
        Context app = owner.getApplicationContext();
        require(OBSERVER.equals(app.getPackageName()) && Looper.myLooper() != Looper.getMainLooper()
                && end > now() && end - now() <= TimeUnit.SECONDS.toNanos(90)
                && cutoff - now() <= TimeUnit.SECONDS.toNanos(30));
        Binding binding = new Binding(app, end);
        try {
            register.accept(binding);
            binding.connect(cutoff);
            return binding;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw binding.failed(new IllegalStateException("observer_interrupted"));
        } catch (RuntimeException failure) {
            throw binding.failed(failure);
        } catch (Error failure) {
            throw binding.failed(failure);
        }
    }

    // Per attempt, without a reference back to the Context, Binding or inbox.
    static final class ReleaseReceipt extends Exception {
        private volatile String status = "not_started";
        private volatile RuntimeException failure;

        private ReleaseReceipt() {
            super("observer_unbind_pending_at_failure", null, false, false);
        }

        String releaseStatus() { return status; }
        RuntimeException cleanupFailure() { return failure; }
    }

    static final class Binding implements ServiceConnection, AutoCloseable {
        private final Context app;
        private final long end;
        private final ComponentName component;
        private final CountDownLatch connected = new CountDownLatch(1);
        private final ScheduledThreadPoolExecutor timer = new ScheduledThreadPoolExecutor(1);
        private ObserverInbox inbox;
        private boolean registered, reading;
        private volatile boolean closed;
        private final ReleaseReceipt receipt = new ReleaseReceipt();
        private int batches;
        private Map<String,Object> firstBatch, secondBatch;
        private boolean issued;
        private Bundle launch;

        private Binding(Context app, long end) {
            this.app = app;
            this.end = end;
            component = new ComponentName(app, ObserverService.class);
            timer.setExecuteExistingDelayedTasksAfterShutdownPolicy(false);
        }

        private void connect(long cutoff) throws InterruptedException {
            require(!closed && now() < cutoff);
            Intent intent = new Intent().setComponent(component);
            boolean bound;
            synchronized (this) {
                require(!closed && now() < cutoff);
            }
            try {
                bound = app.bindService(intent, this, Context.BIND_AUTO_CREATE);
            } finally {
                // Even false or SecurityException can follow registration. A synchronous
                // disconnect during bind transfers the one unbind obligation back here.
                // Publish the obligation before either path can release it. Failures
                // preparing the Intent never enter this try/finally.
                receipt.status = "unconfirmed";
                boolean stale;
                synchronized (this) {
                    stale = closed;
                    registered = !stale;
                }
                if (stale) release();
            }
            require(!closed && bound && now() < cutoff);
            // During connection the bounded waiter owns timeout cleanup. Hand
            // off to the timer only after a callback, using the same deadline.
            require(connected.await(cutoff - now(), TimeUnit.NANOSECONDS));
            synchronized (this) {
                require(!closed && inbox != null && now() < cutoff);
                timer.schedule(this::retire, end - now(), TimeUnit.NANOSECONDS);
                require(now() < cutoff);
            }
        }

        @Override public void onServiceConnected(ComponentName name, IBinder service) {
            try {
                synchronized (this) {
                    require(!closed && inbox == null && component.equals(name)
                            && service instanceof Local && now() < end);
                    ((Local) service).claim(this);
                    inbox = new ObserverInbox(app, end);
                    connected.countDown();
                }
            } catch (RuntimeException lost) { retire(); }
        }

        @Override public void onNullBinding(ComponentName name) { retire(); }
        @Override public void onBindingDied(ComponentName name) { retire(); }
        @Override public void onServiceDisconnected(ComponentName name) { retire(); }

        Map<String,Object> read(String challenge, long budgetNanos) {
            long start = now();
            return readUntil(challenge, budgetNanos > 0 && start < end
                    ? start + Math.min(budgetNanos, end - start) : start);
        }

        Map<String,Object> readUntil(String challenge, long cutoff) {
            try {
                require(cutoff <= end && now() < cutoff);
                ObserverInbox source;
                boolean second;
                synchronized (this) {
                    require(!closed && !reading && batches < 2 && inbox != null && now() < cutoff
                            && Looper.myLooper() != Looper.getMainLooper());
                    source = inbox;
                    second = batches == 1;
                    reading = true;
                }
                Map<String,Object> batch = source.inventoryUntil(second, challenge, cutoff, () -> !closed);
                synchronized (this) {
                    require(!closed && now() < cutoff);
                    if (second) secondBatch = batch;
                    else firstBatch = batch;
                    batches++;
                    reading = false;
                    return batch;
                }
            } catch (RuntimeException failure) {
                throw failed(failure);
            } catch (Error failure) {
                throw failed(failure);
            }
        }

        // Local continuation only. The exact immutable batches correlate the
        // owner's independent checks; they are not proof of authorization.
        // No Binder method, Intent, external recipient or launch is exposed.
        Bundle takeRunnerArguments(Map<String,Object> first, Map<String,Object> second) {
            try {
                synchronized (this) {
                    require(!closed && !reading && !issued && batches == 2 && inbox != null
                            && first == firstBatch && second == secondBatch
                            && first != null && second != null && first != second && now() < end);
                    issued = true;
                    firstBatch = secondBatch = null;
                }
                // Reserve once, but never block revocation on PackageManager.
                RunnerRecipient.check(app, second, end, () -> !closed);
                synchronized (this) {
                    require(!closed && inbox != null && now() < end);
                    Bundle arguments = inbox.issue();
                    require(!closed && now() < end);
                    launch = arguments;
                    return launch;
                }
            } catch (RuntimeException failure) {
                throw failed(failure);
            } catch (Error failure) {
                throw failed(failure);
            }
        }

        // Only the in-process owner keeps the original Bundle. The runner
        // gets a parcel, never this local handle. No wait on Binder under the
        // binding monitor. The inbox enforces order and token + session identity.
        Context discoveryContext() { return app; }
        long discoveryDeadline() { return end; }
        boolean discoveryLive() { return !closed && now() < end; }
        void pinDiscovery(Bundle original, int uid, int pid, IBinder token) {
            observe(original, source -> { source.pinDiscovery(uid,pid,token); return null; });
        }

        private <T> T observe(Bundle original, java.util.function.Function<ObserverInbox,T> event) {
            try {
                ObserverInbox source;
                synchronized (this) {
                    require(!closed && launch != null && original == launch && now() < end);
                    source = inbox;
                }
                T result = event.apply(source);
                synchronized (this) {
                    require(!closed && source == inbox && now() < end);
                    return result;
                }
            } catch (RuntimeException failure) {
                throw failed(failure);
            } catch (Error failure) {
                throw failed(failure);
            }
        }

        // The owner must independently authenticate the inner HTTP replies.
        // Neither this handle nor a matching id is a release credential.
        Map<String,Object> createdReply(Bundle original, String session) {
            return observe(original, source -> source.createdReply(session));
        }

        void deletedReply(Bundle original, String session) {
            observe(original, source -> { source.deletedReply(session); return null; });
        }

        boolean finishCorrelation(Bundle original, String session) {
            return finishReceipt(original, session) != null;
        }

        // Android elapsed timestamps, not a -w exit or helper terminal.
        Map<String,Object> finishReceipt(Bundle original, String session) {
            Map<String,Object> matched = observe(original, source -> source.receipt(session));
            close();
            // Synchronous unbind can outlast the observation budget. Keep its
            // actual receipt, but only commit a timely correlation.
            return "unbound".equals(releaseStatus()) && now() < end ? matched : null;
        }

        String releaseStatus() { return receipt.releaseStatus(); }
        RuntimeException cleanupFailure() { return receipt.cleanupFailure(); }

        private void release() {
            try {
                app.unbindService(this);
                receipt.status = "unbound";
            } catch (RuntimeException lost) {
                receipt.failure = new IllegalStateException("observer_unbind_unconfirmed", lost);
                receipt.status = "unbind_failed";
            }
        }

        <T extends Throwable> T failed(T primary) {
            retire();
            // A callback may own teardown even when connect never returned a Binding.
            // Read status first so a racing completion is visible via either path.
            Throwable secondary = "unconfirmed".equals(releaseStatus()) ? receipt : cleanupFailure();
            if (secondary != null && primary != secondary) primary.addSuppressed(secondary);
            return primary;
        }

        @Override public void close() {
            if (retire() && cleanupFailure() != null) throw cleanupFailure();
        }

        private boolean retire() {
            ObserverInbox source;
            boolean release;
            synchronized (this) {
                if (closed) return false;
                closed = true;
                source = inbox;
                inbox = null;
                firstBatch = secondBatch = null;
                launch = null;
                release = registered;
            }
            timer.shutdown();
            try {
                if (source != null) source.close();
            } finally {
                if (release) release();
                connected.countDown();
            }
            return true;
        }
    }
}
