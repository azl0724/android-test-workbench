package workbench.runner;

import android.app.Instrumentation;
import android.content.Context;
import android.os.*;
import java.util.Collections;

/** JVM only. The Android API surface, clock, signatures and inventory are synthetic. */
public class DetachedProtocolCase {
    public static void main(String[] args) {
        String mode = Binder.mode = args[0];
        Build.VERSION.SDK_INT = 34;
        SystemClock.now = 1;
        String challenge = String.join("", Collections.nCopies(64, "b"));
        Instrumentation runner = new Instrumentation();
        Object server = new Object(), session = new Object();
        ObserverInbox owner = new ObserverInbox(new Context(), 10000);
        owner.inventory(false, challenge.replace('b','a'), 1000);
        owner.inventory(true, challenge, 1000);
        Bundle launch = owner.issue();
        boolean accepted = false;
        try {
            if (mode.equals("reissue")) owner.issue();
            if (mode.equals("expired")) SystemClock.now = 10000;
            Binder.uid = 42;
            try (RunnerSource scope = RunnerSource.enter(runner, server,
                    mode.equals("missing") ? new Bundle() : launch)) {
                if (mode.equals("revoked")) owner.close();
                RunnerSource.creating(runner,server).created(session,"s","s");
                Binder.uid = 43;
                owner.createdReply(mode.equals("session") ? "other" : "s");
                Binder.uid = 42;
                RunnerSource.deleting(runner,server,session,"s").deleteScheduled(true);
                Binder.uid = 43;
                owner.deletedReply("s");
            }
            if (!mode.equals("no-death")) {
                Binder.dead = true;
                Binder.listener.binderDied();
            }
            accepted = owner.finish("s");
        } catch (IllegalStateException denied) {
            if (mode.equals("healthy")) throw denied;
        } finally { owner.close(); }
        if (accepted != mode.equals("healthy")) throw new AssertionError(mode);
        if ((mode.equals("uid") || mode.equals("certificate") || mode.equals("expired"))
                && Binder.frames != 0) throw new AssertionError("premature disclosure");
        if (accepted && Binder.frames != 3) throw new AssertionError("missing frame");
    }
}
