package workbench.runner;

import android.app.Instrumentation;
import android.os.Binder;
import android.os.IBinder;
import android.os.SystemClock;

/** Detached test source only. No service, receiver, signing or transport API. */
public final class RunnerSource implements AutoCloseable {
    private static RunnerSource current;
    private static boolean spent;
    private final RunnerLedger ledger;
    // Minted here in the actual runner process, never obtained from arguments.
    private final Binder lifetime = new Binder();

    private RunnerSource(Instrumentation runner, Object server) {
        ledger = new RunnerLedger(runner, server, SystemClock.elapsedRealtimeNanos());
    }

    public static synchronized RunnerSource enter(Instrumentation runner, Object server) {
        if (spent) throw new IllegalStateException("runner_entry_spent");
        spent = true;
        current = new RunnerSource(runner, server);
        return current;
    }

    private static RunnerSource active() {
        if (current == null) throw new IllegalStateException("runner_not_active");
        return current;
    }

    public static synchronized RunnerSource creating(Instrumentation runner, Object server) {
        active().ledger.creating(runner, server);
        return current;
    }

    public void created(Object session, String actual, String returned) {
        ledger.created(session, actual, returned, SystemClock.elapsedRealtimeNanos());
    }

    public static synchronized RunnerSource deleting(Instrumentation runner, Object server,
                                                       Object session, String requested) {
        active().ledger.deleting(runner, server, session, requested);
        return current;
    }

    public void deleteScheduled(boolean posted) {
        ledger.scheduled(posted, SystemClock.elapsedRealtimeNanos());
    }

    // Package-private local consumption. Not a credential or an IPC endpoint.
    static synchronized Observation take(Instrumentation runner, RunnerLedger.Fact fact, long end) {
        RunnerSource source = active();
        RunnerLedger.Sample sample = source.ledger.take(runner, fact, SystemClock.elapsedRealtimeNanos(), end);
        return new Observation(source.lifetime, sample);
    }

    static final class Observation {
        final IBinder token;
        final RunnerLedger.Sample sample;
        private Observation(IBinder token, RunnerLedger.Sample sample) {
            this.token = token;
            this.sample = sample;
        }
    }

    @Override public void close() {
        synchronized (RunnerSource.class) {
            ledger.close();
            if (current == this) current = null;
        }
    }
}
