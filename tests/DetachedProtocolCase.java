package workbench.runner;

import android.app.Instrumentation;
import android.content.Context;
import android.os.*;
import java.util.Collections;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;

/** JVM only. The Android API surface, clock, signatures and inventory are synthetic. */
public class DetachedProtocolCase {
    private static int collisions;

    // The first request remains inside transact until the competing thread returns.
    private static void compete(Instrumentation runner, Object server) {
        FutureTask<Void> duplicate = new FutureTask<>(() -> {
            try { CreateBoundary.create(runner, server); }
            catch (IllegalStateException denied) { return null; }
            throw new AssertionError("second create admitted");
        });
        Thread worker = new Thread(duplicate);
        worker.setDaemon(true);
        worker.start();
        try { duplicate.get(2, TimeUnit.SECONDS); }
        catch (Exception failed) { throw new AssertionError(failed); }
        collisions++;
    }

    public static void main(String[] args) throws Exception {
        String mode = Binder.mode = args[0];
        Build.VERSION.SDK_INT = 34;
        SystemClock.now = 1;
        String challenge = String.join("", Collections.nCopies(64, "b"));
        Instrumentation runner = new Instrumentation();
        Object server = new CreateBoundary.ServerInstrumentation(), session = new CreateBoundary.Session();
        CreateBoundary.selected = (CreateBoundary.Session) session;
        ObserverInbox owner = new ObserverInbox(new Context(), 10000);
        owner.inventory(false, challenge.replace('b','a'), 1000);
        owner.inventory(true, challenge, 1000);
        Bundle launch = owner.issue();
        boolean accepted = false;
        boolean concurrent = mode.startsWith("duplicate-");
        boolean expiry = mode.startsWith("expire-");
        boolean partial = mode.startsWith("partial-");
        boolean existing = mode.startsWith("existing-");
        boolean failed = false;
        boolean healthy = mode.equals("healthy") || mode.startsWith("flags-") || concurrent;
        try {
            if (mode.equals("reissue")) owner.issue();
            if (mode.equals("expired")) SystemClock.now = 10000;
            Binder.uid = 42;
            try (RunnerSource scope = RunnerSource.enter(runner, server,
                    mode.equals("missing") ? new Bundle() : launch)) {
                if (mode.equals("no-bind")) {
                    try {
                        RunnerSource.creating(runner, server);
                        throw new AssertionError("pre-bind create");
                    } catch (IllegalStateException expected) { }
                    scope.awaitBinding(server, () -> {
                        SystemClock.now=10000;
                        return false;
                    });
                    throw new AssertionError("late bind");
                }
                scope.awaitBinding(server, () -> !mode.equals("bind-lost") || Binder.frames == 0);
                if (mode.equals("late-denied")) Binder.mode="observer-denied";
                if (mode.equals("late-disabled")) Binder.mode="disabled";
                if (mode.equals("revoked")) owner.close();
                CreateBoundary.revoke = scope::close;
                if (mode.equals("existing-o")) CreateBoundary.ActivityOrientationListener.instance.start();
                if (mode.equals("existing-n")) CreateBoundary.NotificationListener.instance.start();
                if (mode.equals("expired-entered")) SystemClock.now = 10000;
                Runnable overlap = () -> {
                    compete(runner, server);
                    if (!concurrent && !expiry) scope.close();
                };
                if (mode.endsWith("-before")) Binder.beforeGrant = overlap;
                if (mode.endsWith("-after")) Binder.afterGrant = overlap;
                try {
                    CreateBoundary.create(runner,server);
                    if (expiry || partial || existing) throw new AssertionError("false success");
                } catch (IllegalStateException failure) {
                    failed = true;
                    if (partial) {
                        if (!"registration".equals(failure.getMessage())
                                || failure.getSuppressed().length != (mode.endsWith("-post") ? 1 : 0))
                            throw new AssertionError("wrong primary/secondary", failure);
                        if (CreateBoundary.pending != null) CreateBoundary.pending.run();
                    }
                    if (expiry) {
                        if (!"runner_observation_lost".equals(failure.getMessage()))
                            throw new AssertionError("primary lost",failure);
                        if ((mode.equals("expire-post") || mode.equals("expire-clear"))
                                && failure.getSuppressed().length != 1)
                            throw new AssertionError("missing secondary failure");
                        if (mode.equals("expire-delayed")) SystemClock.now += 2000000000L;
                        if (mode.equals("expire-replaced")) CreateBoundary.selected = new CreateBoundary.Session();
                        if (CreateBoundary.pending != null) CreateBoundary.pending.run();
                        try {
                            CreateBoundary.delete(session,"s");
                            throw new AssertionError("replayed delete");
                        } catch (IllegalStateException expected) { /* no second cleanup */ }
                    }
                    throw failure;
                }
                Binder.uid = 43;
                owner.createdReply(mode.equals("session") ? "other" : "s");
                Binder.uid = 42;
                CreateBoundary.delete(session,"s");
                Binder.uid = 43;
                if (mode.equals("no-receipt")) {
                    SystemClock.now = 10000;
                    scope.awaitDeleteReceipt();
                    throw new AssertionError("missing delete receipt");
                }
                owner.deletedReply("s");
                scope.awaitDeleteReceipt();
            }
            if (!mode.equals("no-death")) {
                Binder.dead = true;
                Binder.listener.binderDied();
            }
            accepted = owner.finish("s");
        } catch (IllegalStateException denied) {
            if (healthy) throw denied;
        } finally { owner.close(); }
        if (accepted != healthy) throw new AssertionError(mode);
        if ((mode.endsWith("-before") || mode.endsWith("-after")) && collisions != 1)
            throw new AssertionError("missing overlap");
        if (healthy && (CreateBoundary.clears != 1 || CreateBoundary.inactive() != 2
                || CreateBoundary.scheduled != 0)) throw new AssertionError("cleanup lost");
        if (existing || partial) {
            if (!failed || Binder.frames != 1 || Binder.admissions != 1) throw new AssertionError();
            if (existing) {
                if (CreateBoundary.inactive() != 0 || CreateBoundary.listeners != 1
                        || CreateBoundary.assignments != 0 || CreateBoundary.resets != 0
                        || CreateBoundary.scheduled != 0) throw new AssertionError("external listener");
            } else {
                String order = mode.startsWith("partial-o") ? "O" : "NO";
                if (!order.equals(CreateBoundary.order) || CreateBoundary.inactive() != order.length()
                        || CreateBoundary.scheduled != 1 || CreateBoundary.clears != 1
                        || CreateBoundary.shutdowns != (mode.endsWith("-post") ? 0 : 1))
                    throw new AssertionError("partial rollback");
            }
            return;
        }
        if (expiry) {
            boolean locked = mode.startsWith("expire-lock");
            int clear = locked || mode.equals("expire-changed") || mode.equals("expire-stale") ? 0 : 1;
            int stopped = mode.equals("expire-listener") ? 0 : clear*2;
            int queued = stopped == 0 || mode.equals("expire-handler") ? 0 : 1;
            int shutdown = mode.equals("expire-replaced") || mode.equals("expire-post")
                    || mode.equals("expire-delayed") || mode.equals("expire-server") ? 0 : queued;
            if (!failed || locked != CreateBoundary.crossed || Binder.frames != 1 || Binder.admissions != 1
                    || CreateBoundary.clears != clear
                    || CreateBoundary.inactive() != stopped || CreateBoundary.scheduled != queued
                    || CreateBoundary.shutdowns != shutdown)
                throw new AssertionError("cleanup "+CreateBoundary.inactive()+"/"+CreateBoundary.scheduled);
        }
        if ((mode.equals("disabled") || mode.equals("last-denied")) && Binder.frames!=0)
            throw new AssertionError("unexpected entry");
        if (mode.startsWith("late-") && Binder.frames!=1)
            throw new AssertionError("missing prior entry");
        if (mode.equals("no-bind") && Binder.frames != 0)
            throw new AssertionError("premature bind");
        int count = healthy || expiry || mode.equals("no-receipt") || mode.startsWith("receipt-") || mode.equals("instance") || mode.equals("session")
                || mode.equals("no-death") ? 1 : 0;
        if (CreateBoundary.resets != count || CreateBoundary.assignments != count
                || CreateBoundary.listeners != 2*count) throw new AssertionError("effects: "+mode);
        if (Binder.admissions > 1 || (healthy && Binder.admissions != 1))
            throw new AssertionError("admission count");
        if ((mode.equals("uid") || mode.equals("certificate") || mode.equals("expired"))
                && Binder.frames != 0) throw new AssertionError("premature disclosure");
        if (accepted && Binder.frames != 3) throw new AssertionError("missing frame");
    }
}
