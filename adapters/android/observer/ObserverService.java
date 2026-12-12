package workbench.runner;

import android.app.Service;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Binder;
import android.os.IBinder;
import android.os.Looper;
import java.util.Map;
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
            if (binding != null) binding.close();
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
        Context app = owner.getApplicationContext();
        require(OBSERVER.equals(app.getPackageName()) && Looper.myLooper() != Looper.getMainLooper()
                && end > now() && end - now() <= TimeUnit.SECONDS.toNanos(30));
        Binding binding = new Binding(app, end);
        boolean ready = false;
        try {
            binding.connect();
            ready = true;
            return binding;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("observer_interrupted");
        } finally {
            if (!ready) binding.close();
        }
    }

    static final class Binding implements ServiceConnection, AutoCloseable {
        private final Context app;
        private final long end;
        private final ComponentName component;
        private final CountDownLatch connected = new CountDownLatch(1);
        private final ScheduledThreadPoolExecutor timer = new ScheduledThreadPoolExecutor(1);
        private ObserverInbox inbox;
        private boolean registered, closed, reading;
        private int batches;

        private Binding(Context app, long end) {
            this.app = app;
            this.end = end;
            component = new ComponentName(app, ObserverService.class);
            timer.setExecuteExistingDelayedTasksAfterShutdownPolicy(false);
        }

        private void connect() throws InterruptedException {
            require(now() < end);
            boolean bound = app.bindService(new Intent().setComponent(component), this, Context.BIND_AUTO_CREATE);
            boolean stale;
            synchronized (this) {
                stale = closed;
                if (!stale) registered = true;
            }
            if (stale) app.unbindService(this);
            require(!stale && bound && now() < end);
            // During connection the bounded waiter owns timeout cleanup. Hand
            // off to the timer only after a callback, using the same deadline.
            require(connected.await(end - now(), TimeUnit.NANOSECONDS));
            synchronized (this) {
                require(!closed && inbox != null && now() < end);
                timer.schedule(this::close, end - now(), TimeUnit.NANOSECONDS);
                require(now() < end);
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
            } catch (RuntimeException lost) { close(); }
        }

        @Override public void onNullBinding(ComponentName name) { close(); }
        @Override public void onBindingDied(ComponentName name) { close(); }
        @Override public void onServiceDisconnected(ComponentName name) { close(); }

        Map<String,Object> read(String challenge, long budgetNanos) {
            boolean complete = false;
            try {
                ObserverInbox source;
                boolean second;
                synchronized (this) {
                    require(!closed && !reading && batches < 2 && inbox != null && now() < end
                            && budgetNanos > 0 && Looper.myLooper() != Looper.getMainLooper());
                    source = inbox;
                    second = batches == 1;
                    reading = true;
                }
                Map<String,Object> batch = source.inventory(second, challenge, budgetNanos);
                synchronized (this) {
                    require(!closed && now() < end);
                    batches++;
                    reading = false;
                    complete = true;
                    return batch;
                }
            } finally {
                if (!complete) close();
            }
        }

        @Override public void close() {
            ObserverInbox source;
            boolean release;
            synchronized (this) {
                if (closed) return;
                closed = true;
                source = inbox;
                inbox = null;
                release = registered;
                connected.countDown();
            }
            timer.shutdown();
            try {
                if (source != null) source.close();
            } finally {
                if (release) app.unbindService(this);
            }
        }
    }
}
