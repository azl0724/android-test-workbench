package workbench.runner;

import android.content.Context;
import android.os.Build;
import android.os.IBinder;
import android.os.SystemClock;
import java.util.Collections;
import workbench.diagnostics.ObservationAttempt;

/** Two independent subscriptions; identical challenge and times on purpose. */
public final class ArmedTokenCase implements IBinder {
    private static final String FIRST = String.join("", Collections.nCopies(64, "a"));
    private static final String SECOND = String.join("", Collections.nCopies(64, "b"));
    private final ObservationAttempt attempt;
    private DeathRecipient recipient;
    private boolean alive = true;

    private ArmedTokenCase() {
        SystemClock.now = 1;
        attempt = new ObservationAttempt(new Context(), 1000);
        attempt.inventory(FIRST, 900);
        attempt.inventory(SECOND, 900);
        SystemClock.now = 100;
        attempt.arm(this);
        SystemClock.now = 300;
        attempt.started(this);
        SystemClock.now = 500;
        attempt.deleted(this);
    }

    public boolean isBinderAlive() { return alive; }
    public void linkToDeath(DeathRecipient r, int flags) {
        if (recipient != null) throw new AssertionError();
        recipient = r;
    }
    public boolean unlinkToDeath(DeathRecipient r, int flags) {
        if (recipient != r) throw new AssertionError();
        recipient = null;
        return true;
    }
    private void die() {
        SystemClock.now = 600;
        alive = false;
        recipient.binderDied();
    }

    private boolean finish(IBinder bound, IBinder middle, String challenge) {
        try {
            return ObserverCorrelation.finish(attempt, bound, "inner", challenge,
                    new IBinder[]{bound,middle,bound}, "inner","inner",50,200,400);
        } catch (IllegalStateException closedOrUnconfirmed) {
            return false;
        }
    }

    public static void main(String[] args) {
        Build.VERSION.SDK_INT = 34;
        String mode = args[0];
        ArmedTokenCase a = new ArmedTokenCase(), b = new ArmedTokenCase();
        if (!mode.equals("alive")) a.die();
        if (mode.equals("foreign-dead")) b.die();
        IBinder bound = mode.startsWith("foreign-") ? b : a;
        boolean accepted = a.finish(bound, mode.equals("one-changed") ? b : bound,
                                    mode.equals("challenge") ? FIRST : SECOND);
        if (accepted != mode.equals("healthy")) throw new AssertionError(mode);
        if (a.finish(a,a,SECOND)) throw new AssertionError("reused");
        if (b.alive) b.die();
        if (!b.finish(b,b,SECOND)) throw new AssertionError("other attempt affected");
    }
}
