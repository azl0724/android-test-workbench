package workbench.runner;

import android.content.*;
import android.content.pm.PackageManager;
import android.system.Os;
import android.os.*;
import java.util.Collections;
import java.util.concurrent.*;

/** Local callbacks and synthetic inventory only. */
public final class ObserverBindingCase extends Context {
    private final ObserverService service = new ObserverService();
    private final CountDownLatch released = new CountDownLatch(1);
    private final CountDownLatch registered = new CountDownLatch(1);
    private final CountDownLatch resumeRelease = new CountDownLatch(1);
    private final String mode;
    private int binds, releases;
    private ServiceConnection first;
    private long deadline;

    private ObserverBindingCase(String mode) { this.mode = mode; }

    @Override public String getPackageName() {
        return mode.equals("package") ? "other" : super.getPackageName();
    }

    @Override public boolean bindService(Intent i, ServiceConnection c, int flags) {
        if (flags != BIND_AUTO_CREATE || i.getExtras() != null ||
                !new ComponentName(this,ObserverService.class).equals(i.getComponent()))
            throw new AssertionError();
        if (++binds == 1) first = c;
        if (mode.equals("fail-bound-expiry")) {
            SystemClock.now = 180000001L;
            return true;
        }
        if (mode.startsWith("pending-")) {
            registered.countDown();
            return true;
        }
        if (mode.equals("security") || mode.equals("fail-security")) throw new SecurityException("bind");
        if (mode.equals("fail-bind")) return false;
        if (mode.equals("security-null")) {
            c.onNullBinding(i.getComponent());
            throw new SecurityException("bind");
        }
        if (mode.equals("denied")) return false;
        if (mode.equals("no-callback")) return true;
        if (mode.equals("extras")) i.extras = new Bundle();
        if (mode.equals("late")) SystemClock.now = Long.MAX_VALUE - 100;
        IBinder b = mode.equals("foreign") ? new Binder() : service.onBind(i);
        if (mode.equals("null") || b == null) c.onNullBinding(i.getComponent());
        else c.onServiceConnected(i.getComponent(), b);
        if (mode.equals("security-callback")) throw new SecurityException("bind");
        return true;
    }

    @Override public synchronized void unbindService(ServiceConnection c) {
        releases++;
        switch (mode) {
        case "finish-before": SystemClock.now = deadline - 1; break;
        case "finish-at": SystemClock.now = deadline; break;
        case "finish-after": SystemClock.now = deadline + 1; break;
        case "finish-slow":
            try { TimeUnit.MILLISECONDS.sleep(330); }
            catch (InterruptedException e) { throw new AssertionError(e); }
            break;
        case "finish-error": throw new IllegalArgumentException("unbind");
        }
        if (c == first) released.countDown();
        if (mode.startsWith("pending-")) {
            try {
                if (!resumeRelease.await(3,TimeUnit.SECONDS)) throw new AssertionError("stuck");
            } catch (InterruptedException e) { throw new AssertionError(e); }
            if (mode.endsWith("-fail")) throw new IllegalArgumentException("late unbind");
        }
        if (mode.startsWith("fail-")) throw new IllegalArgumentException("unbind");
    }

    private void pendingRelease() throws Exception {
        FutureTask<IllegalStateException> bind = new FutureTask<>(() -> {
            try { ObserverService.bindInventory(this,180000001L); }
            catch (IllegalStateException primary) { return primary; }
            throw new AssertionError("unexpected binding");
        });
        Thread caller = new Thread(bind);
        caller.start();
        if (!registered.await(2,TimeUnit.SECONDS)) throw new AssertionError();
        long limit = System.nanoTime()+TimeUnit.SECONDS.toNanos(1);
        while (caller.getState()!=Thread.State.TIMED_WAITING && caller.isAlive()
                && System.nanoTime()<limit) Thread.yield();
        if (caller.getState()!=Thread.State.TIMED_WAITING) throw new AssertionError("not waiting");
        FutureTask<Void> callback = new FutureTask<>(() -> {
            if (mode.startsWith("pending-null")) first.onNullBinding(null);
            else if (mode.startsWith("pending-death")) first.onBindingDied(null);
            else first.onServiceDisconnected(null);
            return null;
        });
        new Thread(callback).start();
        ObserverService.ReleaseReceipt receipt;
        try {
            if (!released.await(1,TimeUnit.SECONDS)) throw new AssertionError();
            IllegalStateException primary = bind.get(1,TimeUnit.SECONDS);
            if (!"handoff_unconfirmed".equals(primary.getMessage())
                    || primary.getSuppressed().length != 1) throw new AssertionError(primary);
            receipt = (ObserverService.ReleaseReceipt) primary.getSuppressed()[0];
            if (!"unconfirmed".equals(receipt.releaseStatus()) || receipt.cleanupFailure()!=null)
                throw new AssertionError("premature verdict");
        } finally { resumeRelease.countDown(); }
        callback.get(1,TimeUnit.SECONDS);
        first.onBindingDied(null);
        if (mode.endsWith("-fail")) {
            if (!"unbind_failed".equals(receipt.releaseStatus()) || receipt.cleanupFailure()==null
                    || !"observer_unbind_unconfirmed".equals(receipt.cleanupFailure().getMessage())
                    || !"late unbind".equals(receipt.cleanupFailure().getCause().getMessage()))
                throw new AssertionError("lost late failure");
        } else if (!"unbound".equals(receipt.releaseStatus()) || receipt.cleanupFailure()!=null)
            throw new AssertionError("lost late success");
        if (PackageManager.queries!=0 || Os.opens!=0 || releases!=1) throw new AssertionError();
    }

    static void denied(Runnable action) {
        try { action.run(); } catch (IllegalStateException expected) { return; }
        throw new AssertionError("unexpected acceptance");
    }

    private void interruptedRead(String challenge, long end) throws Exception {
        ObserverService.Binding binding = ObserverService.bindInventory(this,end);
        CountDownLatch entered = new CountDownLatch(1), resume = new CountDownLatch(1);
        Runnable stall = () -> {
            entered.countDown();
            try {
                if (!resume.await(2,TimeUnit.SECONDS)) throw new AssertionError("revocation blocked");
            } catch (InterruptedException e) { throw new AssertionError(e); }
        };
        boolean open = mode.equals("open-close");
        if (open) Os.hook = stall; else PackageManager.hook = stall;
        FutureTask<Void> worker = new FutureTask<>(() -> {
            denied(() -> binding.read(challenge,1000000000L));
            return null;
        });
        new Thread(worker).start();
        if (!entered.await(2,TimeUnit.SECONDS)) throw new AssertionError("not dispatched");
        switch (mode) {
        case "pm-death": first.onBindingDied(null); break;
        case "pm-disconnect": first.onServiceDisconnected(null); break;
        case "pm-destroy": service.onDestroy(); break;
        default: binding.close();
        }
        resume.countDown();
        worker.get(2,TimeUnit.SECONDS);
        if (PackageManager.queries != (open?3:1) || Os.opens != (open?1:0)
                || Os.reads != 0 || Os.closes != Os.opens || !"unbound".equals(binding.releaseStatus()))
            throw new AssertionError("continued after revoke");
    }

    static void primary(Runnable op, String expected, int suppressed) {
        try { op.run(); } catch (RuntimeException e) {
            if (!expected.equals(e.getMessage()) || e.getSuppressed().length != suppressed
                    || (suppressed != 0 && !"observer_unbind_unconfirmed".equals(
                        e.getSuppressed()[0].getMessage()))) throw new AssertionError(e);
            return;
        }
        throw new AssertionError("unexpected acceptance");
    }

    public static void main(String[] args) throws Exception {
        String mode = args[0];
        ObserverBindingCase app = new ObserverBindingCase(mode);
        SystemClock.now = 1;
        Build.VERSION.SDK_INT = 34;
        Looper.main = mode.equals("main");
        SystemClock.realtime = mode.equals("finish-slow");
        long end = SystemClock.realtime ? System.nanoTime()+TimeUnit.MILLISECONDS.toNanos(300) :
                mode.equals("expired") ? 1 :
                mode.equals("timeout") || mode.equals("no-callback") || mode.equals("fail-timer")
                        ? 150000000L : mode.equals("run-limit") ? 250000000L : 2000000000L;
        app.deadline = end;
        String a = String.join("",Collections.nCopies(64,"a")), b = a.replace('a','b');
        switch (mode) {
        case "owned-cycle": case "owned-other": case "owned-session": case "owned-revoke":
        case "finish-at": case "finish-before": case "finish-after": case "finish-slow": case "finish-error":
        case "owned-no-death": case "owned-no-reply": {
            Binder.mode = mode;
            try (ObserverService.Binding owner = ObserverService.bindInventory(app,end)) {
                long budget = SystemClock.realtime ? 300000000L : 10000L;
                Bundle original=owner.takeRunnerArguments(owner.read(a,budget),owner.read(b,budget));
                android.app.Instrumentation instrument=new android.app.Instrumentation();
                Object server=new Object(), session=new Object();
                Binder.uid=42;
                try (RunnerSource runner=RunnerSource.enter(instrument,server,original)) {
                    runner.awaitBinding(server, () -> true);
                    RunnerSource.creating(instrument,server);
                    runner.allocated(session,"one","one");
                    runner.created(session,"one","one");
                    Binder.uid=43;
                    if (mode.equals("owned-other")) {
                        denied(() -> owner.createdReply(new Bundle(),"one"));
                        break;
                    }
                    if (!b.equals(owner.createdReply(original,"one").get("challenge")))
                        throw new AssertionError("wrong watch");
                    Binder.uid=42;
                    RunnerSource.deleting(instrument,server,session,"one").deletePrepared();
                    Binder.uid=43;
                    if (mode.equals("owned-revoke")) owner.close();
                    if (mode.equals("owned-session") || mode.equals("owned-revoke")) {
                        denied(() -> owner.deletedReply(original,mode.equals("owned-session")?"two":"one"));
                        break;
                    }
                    if (!mode.equals("owned-no-reply")) owner.deletedReply(original,"one");
                }
                if (!mode.equals("owned-no-death")) {
                    Binder.dead=true;
                    Binder.listener.binderDied();
                }
                if (mode.equals("finish-error")) {
                    primary(() -> owner.finishCorrelation(original,"one"),"observer_unbind_unconfirmed",0);
                    if (!"unbind_failed".equals(owner.releaseStatus())) throw new AssertionError();
                } else if (mode.startsWith("finish-")) {
                    boolean result = owner.finishCorrelation(original,"one");
                    if (!"unbound".equals(owner.releaseStatus()) || owner.cleanupFailure()!=null
                            || result != mode.equals("finish-before"))
                        throw new AssertionError(mode+" matched="+result);
                } else if (!mode.equals("owned-cycle")) denied(() -> owner.finishCorrelation(original,"one"));
                else {
                    java.util.Map<String,Object> raw=owner.finishReceipt(original,"one");
                    if (!"one".equals(raw.get("session")) || !b.equals(raw.get("challenge")))
                        throw new AssertionError("wrong correlation");
                    long previous=0;
                    for (String field : new String[]{"bound","opened","created","started",
                            "deletePrepared","deleted","dead"}) {
                        long observed=(Long)raw.get(field);
                        if (observed<=previous) throw new AssertionError("wrong order: "+field);
                        previous=observed;
                    }
                }
                denied(() -> owner.finishCorrelation(original,"one"));
            }
            break;
        }
        case "recipient-missing": case "recipient-target": case "recipient-class":
        case "recipient-uid": case "recipient-signer": case "recipient-mismatch":
        case "recipient-collision-server-test": case "recipient-collision-observer-server":
        case "recipient-collision-observer-test":
        case "recipient-drift": case "recipient-expired": case "recipient-retired":
        case "bootstrap": case "bootstrap-copy": case "bootstrap-stale":
        case "bootstrap-revoke": case "bootstrap-repeat": {
            Binder.mode = mode;
            try (ObserverService.Binding owner = ObserverService.bindInventory(app,end)) {
                java.util.Map<String,Object> one = owner.read(a,10000);
                java.util.Map<String,Object> two = owner.read(b,10000);
                if (mode.startsWith("recipient-")) {
                    PackageManager.mode=mode;
                    if (mode.equals("recipient-retired")) PackageManager.during=owner::close;
                    if (mode.equals("recipient-expired")) PackageManager.finalRead=() -> SystemClock.now=end;
                    denied(() -> owner.takeRunnerArguments(one,two));
                    int queries=PackageManager.queries;
                    if (mode.startsWith("recipient-collision-")) {
                        if (PackageManager.registrations!=0) throw new AssertionError("continued after collision");
                        PackageManager.mode=""; // Healthy identities must not revive a spent reservation.
                    }
                    denied(() -> owner.takeRunnerArguments(one,two));
                    if (queries!=PackageManager.queries || Binder.frames!=0 || app.releases!=1
                            || (mode.equals("recipient-retired") && queries!=13)
                            || (mode.equals("recipient-expired") && PackageManager.registrations!=1))
                        throw new AssertionError("invalid handoff");
                    break;
                }
                if (mode.equals("bootstrap-copy")) {
                    denied(() -> owner.takeRunnerArguments(new java.util.HashMap<>(one),two));
                    break;
                }
                if (mode.equals("bootstrap-stale")) {
                    SystemClock.now=end;
                    denied(() -> owner.takeRunnerArguments(one,two));
                    break;
                }
                Bundle argsForRunner=owner.takeRunnerArguments(one,two);
                if (PackageManager.registrations!=1) throw new AssertionError("registration skipped");
                if (mode.equals("bootstrap-repeat")) denied(() -> owner.takeRunnerArguments(one,two));
                if (mode.equals("bootstrap-revoke")) owner.close();
                Binder.uid=42;
                if (!mode.equals("bootstrap")) {
                    denied(() -> RunnerSource.enter(new android.app.Instrumentation(),new Object(),argsForRunner));
                    break;
                }
                Object activeServer = new Object();
                try (RunnerSource runner=RunnerSource.enter(new android.app.Instrumentation(),
                        activeServer,argsForRunner)) {
                    runner.awaitBinding(activeServer, () -> true);
                    if (Binder.frames!=1 || Binder.listener==null) throw new AssertionError("no ENTER");
                }
            }
            break;
        }
        case "intent-expiry": case "intent-late": case "fail-bound-expiry": {
            long deadline = 180000001L;
            boolean sent = mode.equals("fail-bound-expiry");
            Intent.prepare = () -> SystemClock.now = deadline +
                    (sent ? -1 : mode.equals("intent-late") ? 1 : 0);
            primary(() -> ObserverService.bindInventory(app,deadline),"handoff_unconfirmed",sent?1:0);
            if (app.binds!=(sent?1:0) || app.releases!=app.binds || PackageManager.queries!=0
                    || Os.opens!=0) throw new AssertionError("wrong cleanup obligation");
            return;
        }
        case "pending-null": case "pending-death": case "pending-disconnect":
        case "pending-null-fail": case "pending-death-fail": case "pending-disconnect-fail":
            app.pendingRelease();
            break;
        case "pm-close": case "pm-death": case "pm-disconnect": case "pm-destroy": case "open-close":
            app.interruptedRead(a,end);
            break;
        case "early-batch": {
            ObserverService.Binding owner = ObserverService.bindInventory(app,end);
            Looper.hook = () -> SystemClock.now += 112000000L;
            denied(() -> owner.read(a,40000000L));
            if (PackageManager.queries != 0 || Os.opens != 0) throw new AssertionError("budget restarted");
            break;
        }
        case "run-limit": case "batch-limit": {
            ObserverService.Binding owner = ObserverService.bindInventory(app,end);
            boolean batch = mode.equals("batch-limit");
            PackageManager.hook = () -> SystemClock.now = batch ? 112000000L : end;
            denied(() -> owner.read(a,batch ? 40000000L : 1000000000L));
            if (PackageManager.queries != 1 || Os.opens != 0) throw new AssertionError("late work");
            break;
        }
        case "security": case "security-callback": case "security-null": case "fail-security":
            primary(() -> ObserverService.bindInventory(app,end),"bind",mode.startsWith("fail-")?1:0);
            break;
        case "fail-bind":
            primary(() -> ObserverService.bindInventory(app,end),"handoff_unconfirmed",1);
            break;
        case "fail-read": {
            ObserverService.Binding owner = ObserverService.bindInventory(app,end);
            primary(() -> owner.read("invalid",1000),"helper_inventory_unconfirmed",1);
            break;
        }
        case "fail-timer": {
            ObserverService.Binding owner = ObserverService.bindInventory(app,end);
            if (!app.released.await(2,TimeUnit.SECONDS)) throw new AssertionError();
            long limit = System.nanoTime()+TimeUnit.SECONDS.toNanos(1);
            while ("unconfirmed".equals(owner.releaseStatus()) && System.nanoTime()<limit) Thread.yield();
            if (!"unbind_failed".equals(owner.releaseStatus()) || owner.cleanupFailure()==null)
                throw new AssertionError("lost asynchronous error");
            break;
        }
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
                    if (PackageManager.queries!=12 || Os.opens!=6 || Os.closes!=6) throw new AssertionError();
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
