package workbench.runner;

import android.app.Instrumentation;
import android.os.Binder;
import android.os.Bundle;
import android.os.IBinder;
import android.os.SystemClock;

/** Detached test source only. No service, receiver or signing API. */
public final class RunnerSource implements AutoCloseable {
    private static RunnerSource current;
    private static boolean spent;
    private final RunnerLedger ledger;
    private final RunnerLink link;
    // Minted here in the actual runner process, never obtained from arguments.
    private final Binder lifetime = new Binder();

    private RunnerSource(Instrumentation runner, Object server, RunnerLink link) {
        this.link = link;
        ledger = new RunnerLedger(runner, server, SystemClock.elapsedRealtimeNanos());
    }

    public static RunnerSource enter(Instrumentation runner, Object server, Bundle args) {
        synchronized (RunnerSource.class) {
            if (spent) throw new IllegalStateException("runner_entry_spent");
            spent = true;
        }
        RunnerLink link = new RunnerLink(runner, args);
        RunnerSource scope = new RunnerSource(runner, server, link);
        synchronized (RunnerSource.class) { current = scope; }
        try {
            link.publish(RunnerLedger.Fact.ENTERED);
            return scope;
        } catch (RuntimeException failure) {
            scope.close();
            throw failure;
        }
    }

    private static RunnerSource active() {
        if (current == null) throw new IllegalStateException("runner_not_active");
        return current;
    }

    public static RunnerSource creating(Instrumentation runner, Object server) {
        RunnerSource scope;
        RunnerLedger.Reservation reservation;
        synchronized (RunnerSource.class) {
            scope = active();
            reservation = scope.ledger.reserve(runner, server);
        }
        // Spend the local reservation before IPC. Never retry a lost grant.
        try {
            scope.link.admitCreate(scope.lifetime);
            synchronized (RunnerSource.class) {
                PeerWire.require(current == scope);
                scope.link.checkDeadline();
                scope.ledger.commit(reservation);
                return scope;
            }
        } catch (RuntimeException failure) {
            scope.close();
            throw failure;
        }
    }

    public void beforeReset(Instrumentation runner, Object server) {
        synchronized (RunnerSource.class) {
            PeerWire.require(current == this && ledger.creating(runner, server));
            link.checkDeadline();
        }
    }

    public void allocated(Object session, String actual, String returned) {
        ledger.allocated(session, actual, returned);
    }

    public void created(Object session, String actual, String returned) {
        ledger.created(session, actual, returned, SystemClock.elapsedRealtimeNanos());
        link.publish(RunnerLedger.Fact.CREATED);
        ledger.published();
    }

    public boolean starting(Instrumentation runner, Object server, Object session, String requested) {
        synchronized (RunnerSource.class) {
            if (current != this || !ledger.starting(runner, server, session, requested)) return false;
            link.checkDeadline();
            return true;
        }
    }

    public void retire(Instrumentation runner, Object server, Object session, String requested) {
        synchronized (RunnerSource.class) {
            PeerWire.require(current == this && link.cleanupTimely());
            ledger.retire(runner, server, session, requested);
        }
    }

    public boolean retiring(Instrumentation runner, Object server, Object session, String requested) {
        synchronized (RunnerSource.class) {
            return current == this && ledger.retiring(runner, server, session, requested)
                    && link.cleanupTimely();
        }
    }

    public static synchronized RunnerSource deleting(Instrumentation runner, Object server,
                                                       Object session, String requested) {
        active().ledger.deleting(runner, server, session, requested);
        return current;
    }

    public void deleteScheduled(boolean posted) {
        ledger.scheduled(posted, SystemClock.elapsedRealtimeNanos());
        link.publish(RunnerLedger.Fact.DELETE_SCHEDULED);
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
