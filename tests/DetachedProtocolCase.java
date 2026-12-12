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
            try { CreateBoundary.create(runner, server, new Object()); }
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

    public static void main(String[] args) {
        String mode = Binder.mode = args[0];
        Build.VERSION.SDK_INT = 34;
        SystemClock.now = 1;
        String challenge = String.join("", Collections.nCopies(64, "b"));
        Instrumentation runner = new Instrumentation();
        Object server = new CreateBoundary.ServerInstrumentation(), session = new Object();
        ObserverInbox owner = new ObserverInbox(new Context(), 10000);
        owner.inventory(false, challenge.replace('b','a'), 1000);
        owner.inventory(true, challenge, 1000);
        Bundle launch = owner.issue();
        boolean accepted = false;
        boolean concurrent = mode.startsWith("duplicate-");
        boolean healthy = mode.equals("healthy") || mode.startsWith("flags-") || concurrent;
        try {
            if (mode.equals("reissue")) owner.issue();
            if (mode.equals("expired")) SystemClock.now = 10000;
            Binder.uid = 42;
            try (RunnerSource scope = RunnerSource.enter(runner, server,
                    mode.equals("missing") ? new Bundle() : launch)) {
                if (mode.equals("revoked")) owner.close();
                if (mode.equals("expired-entered")) SystemClock.now = 10000;
                Runnable overlap = () -> {
                    compete(runner, server);
                    if (!concurrent) scope.close();
                };
                if (mode.endsWith("-before")) Binder.beforeGrant = overlap;
                if (mode.endsWith("-after")) Binder.afterGrant = overlap;
                CreateBoundary.create(runner,server,session);
                Binder.uid = 43;
                owner.createdReply(mode.equals("session") ? "other" : "s");
                Binder.uid = 42;
                CreateBoundary.delete(session,"s");
                Binder.uid = 43;
                owner.deletedReply("s");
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
        if ((concurrent || mode.startsWith("closed-")) && collisions != 1)
            throw new AssertionError("missing overlap");
        if (healthy && (CreateBoundary.clears != 1 || CreateBoundary.stops != 2
                || CreateBoundary.scheduled != 1)) throw new AssertionError("cleanup lost");
        int count = healthy || mode.equals("instance") || mode.equals("session")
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
