package workbench.runner;

import android.content.*;
import android.os.*;
import java.util.Collections;
import java.util.concurrent.*;

/** Local callbacks and synthetic inventory only. */
public final class ObserverBindingCase extends Context {
    private final ObserverService service = new ObserverService();
    private final CountDownLatch released = new CountDownLatch(1);
    private final String mode;
    private int binds, releases;
    private ServiceConnection first;

    private ObserverBindingCase(String mode) { this.mode = mode; }

    @Override public String getPackageName() {
        return mode.equals("package") ? "other" : super.getPackageName();
    }

    @Override public boolean bindService(Intent i, ServiceConnection c, int flags) {
        if (flags != BIND_AUTO_CREATE || i.getExtras() != null ||
                !new ComponentName(this,ObserverService.class).equals(i.getComponent()))
            throw new AssertionError();
        if (++binds == 1) first = c;
        if (mode.equals("denied")) return false;
        if (mode.equals("no-callback")) return true;
        if (mode.equals("extras")) i.extras = new Bundle();
        if (mode.equals("late")) SystemClock.now = Long.MAX_VALUE - 100;
        IBinder b = mode.equals("foreign") ? new Binder() : service.onBind(i);
        if (mode.equals("null") || b == null) c.onNullBinding(i.getComponent());
        else c.onServiceConnected(i.getComponent(), b);
        return true;
    }

    @Override public synchronized void unbindService(ServiceConnection c) {
        releases++;
        if (c == first) released.countDown();
    }

    static void denied(Runnable action) {
        try { action.run(); } catch (IllegalStateException expected) { return; }
        throw new AssertionError("unexpected acceptance");
    }

    public static void main(String[] args) throws Exception {
        String mode = args[0];
        ObserverBindingCase app = new ObserverBindingCase(mode);
        SystemClock.now = 1;
        Looper.main = mode.equals("main");
        long end = mode.equals("expired") ? 1 :
                mode.equals("timeout") || mode.equals("no-callback") ? 150000000L : 3000000000L;
        String a = String.join("",Collections.nCopies(64,"a")), b = a.replace('a','b');
        switch (mode) {
        case "healthy": case "busy": case "destroy": case "withdraw": case "timeout": case "duplicate":
            try (ObserverService.Binding owner = ObserverService.bindInventory(app,end)) {
                if (!a.equals(owner.read(a,1000).get("challenge"))) throw new AssertionError();
                if (mode.equals("busy")) denied(() -> ObserverService.bindInventory(app,end));
                if (mode.equals("withdraw")) owner.close();
                if (mode.equals("destroy")) app.service.onDestroy();
                if (mode.equals("timeout") && !app.released.await(2,TimeUnit.SECONDS))
                    throw new AssertionError("no watchdog release");
                if (mode.equals("healthy") || mode.equals("busy")) {
                    if (!b.equals(owner.read(b,1000).get("challenge"))) throw new AssertionError();
                    denied(() -> owner.read(a,1000));
                } else denied(() -> owner.read(mode.equals("duplicate") ? a : b,1000));
            }
            break;
        default:
            denied(() -> ObserverService.bindInventory(app,end));
        }
        boolean early = mode.equals("main") || mode.equals("expired") || mode.equals("package");
        if (app.binds != (early ? 0 : mode.equals("busy") ? 2 : 1) || app.releases != app.binds)
            throw new AssertionError("unbalanced binding");
    }
}
