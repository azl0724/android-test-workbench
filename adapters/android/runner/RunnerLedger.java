package workbench.runner;

/** In-process facts only. Never concludes that a response arrived or a process died. */
final class RunnerLedger {
    enum Fact { ENTERED, CREATED, DELETE_SCHEDULED }
    private enum State { OPEN, CREATING, LIVE, DELETING, SCHEDULED, CLOSED }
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

    synchronized void creating(Object runner, Object owner) {
        check(state == State.OPEN && runner == instrumentation && owner == server);
        state = State.CREATING;
    }

    synchronized void created(Object instance, String actual, String returned, long now) {
        check(state == State.CREATING && instance != null && actual != null
                && !actual.isEmpty() && actual.equals(returned) && now > times[0]);
        session = instance;
        id = actual;
        times[1] = now;
        state = State.LIVE;
    }

    synchronized void deleting(Object runner, Object owner, Object instance, String requested) {
        check(state == State.LIVE && runner == instrumentation && owner == server
                && instance == session && id.equals(requested));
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
        check(state != State.CLOSED && runner == instrumentation && fact != null
                && fact.ordinal() == next && times[next] > 0
                && times[next] <= now && now < deadline);
        return new Sample(fact, times[next++], fact == Fact.ENTERED ? null : id);
    }

    synchronized void close() {
        state = State.CLOSED;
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
