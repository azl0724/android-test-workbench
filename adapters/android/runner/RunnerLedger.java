package workbench.runner;

/** In-process facts only. Never concludes that a response arrived or a process died. */
final class RunnerLedger {
    enum Fact { ENTERED, CREATED, DELETE_SCHEDULED }
    private enum State { OPEN, RESERVED, CREATING, ALLOCATED, PUBLISHING, LIVE,
                         DELETING, SCHEDULED, RETIRING, CLOSED }
    private boolean evidenceLost;
    static final class Reservation { private Reservation() {} }
    private Reservation pending;
    private final Object instrumentation, server;
    private Object session;
    private String id;
    private State state = State.OPEN;
    private final long[] times = new long[Fact.values().length];
    private int next;

    RunnerLedger(Object instrumentation, Object server, long now) {
        this.instrumentation = instrumentation;
        this.server = server;
        check(instrumentation != null && server != null && now > 0);
        times[0] = now;
    }

    private void check(boolean ok) {
        if (!ok) {
            state = State.CLOSED;
            throw new IllegalStateException("runner_observation_lost");
        }
    }

    synchronized void bound(long at) {
        check(state == State.OPEN && next == 0 && at >= times[0]);
        times[0] = at;
    }

    synchronized void received(String acknowledged) {
        check(state == State.SCHEDULED && !evidenceLost && next == 3 && id.equals(acknowledged));
        state = State.CLOSED;
    }

    synchronized Reservation reserve(Object runner, Object owner) {
        // A competing request has no claim on the original attempt or its cleanup.
        if (state != State.OPEN) throw new IllegalStateException("runner_create_spent");
        check(runner == instrumentation && owner == server);
        pending = new Reservation();
        state = State.RESERVED;
        return pending;
    }

    synchronized void commit(Reservation reservation) {
        check(state == State.RESERVED && pending != null && pending == reservation);
        pending = null;
        state = State.CREATING;
    }

    synchronized boolean creating(Object runner, Object owner) {
        return state == State.CREATING && !evidenceLost && runner == instrumentation && owner == server;
    }

    synchronized void allocated(Object instance, String actual, String returned) {
        check(state == State.CREATING && instance != null && actual != null
                && !actual.isEmpty() && actual.equals(returned));
        session = instance;
        id = actual;
        state = State.ALLOCATED;
    }

    synchronized void created(Object instance, String actual, String returned, long now) {
        check(state == State.ALLOCATED && instance == session && id.equals(actual)
                && id.equals(returned) && now > times[0]);
        times[1] = now;
        state = State.PUBLISHING;
    }

    synchronized void published() {
        if (state != State.PUBLISHING || evidenceLost || next != 2)
            throw new IllegalStateException("runner_observation_lost");
        state = State.LIVE;
    }

    synchronized boolean starting(Object runner, Object owner, Object instance, String requested) {
        return state == State.ALLOCATED && !evidenceLost && runner == instrumentation
                && owner == server && instance == session && id.equals(requested);
    }

    // One local compensation, never a DELETE event or a second session grant.
    synchronized void retire(Object runner, Object owner, Object instance, String requested) {
        check((state == State.ALLOCATED || state == State.PUBLISHING)
                && runner == instrumentation && owner == server && instance == session && id.equals(requested));
        evidenceLost = true;
        state = State.RETIRING;
    }

    synchronized boolean retiring(Object runner, Object owner, Object instance, String requested) {
        return state == State.RETIRING && runner == instrumentation && owner == server
                && instance == session && id.equals(requested);
    }

    synchronized void deleting(Object runner, Object owner, Object instance, String requested) {
        if (state != State.LIVE) throw new IllegalStateException("runner_delete_unmatched");
        check(runner == instrumentation && owner == server && instance == session && id.equals(requested));
        state = State.DELETING;
    }

    synchronized void scheduled(boolean posted, long now) {
        check(state == State.DELETING && posted && now > times[1]);
        times[2] = now;
        state = State.SCHEDULED;
    }

    // A local consumer may take each fact once, in order. It must separately
    // authenticate its channel and check revocation before any remote handoff.
    synchronized Sample take(Object runner, Fact fact, long now, long deadline) {
        if (evidenceLost || state == State.CLOSED || runner != instrumentation || fact == null
                || fact.ordinal() != next || times[next] <= 0 || times[next] > now || now >= deadline) {
            evidenceLost = true;
            // Only an assigned, unreported session retains local rollback.
            if (state != State.ALLOCATED && state != State.PUBLISHING && state != State.RETIRING)
                state = State.CLOSED;
            throw new IllegalStateException("runner_observation_lost");
        }
        return new Sample(fact, times[next++], fact == Fact.ENTERED ? null : id);
    }

    synchronized void close() {
        state = State.CLOSED;
        pending = null;
        session = null;
        id = null;
    }

    static final class Sample {
        final Fact fact;
        final long at;
        final String session;
        private Sample(Fact fact, long at, String session) {
            this.fact = fact;
            this.at = at;
            this.session = session;
        }
    }
}
