package workbench.runner;

/** One observer-local invitation. Never hold this monitor across Binder or PM. */
final class HandoffState {
    enum Step { FIRST, SECOND, ISSUE, HELLO, ENTER, ADMIT_CREATE, CREATE, CREATED_REPLY, DELETE, DELETED_REPLY, FINISH }
    private int next;
    private boolean busy, closed;
    private Object token;
    private String session;
    private final long end;
    private long last;

    HandoffState(long end) { this.end = end; }

    private void check(boolean ok) {
        if (!ok) {
            closed = true;
            throw new IllegalStateException("handoff_unconfirmed");
        }
    }

    synchronized void begin(Step step, Object instance, String id, long at, long now) {
        check(!closed && !busy && step.ordinal() == next && now > 0 && now < end);
        busy = true;
        if (step == Step.ENTER) {
            check(instance != null && id == null);
            token = instance;
        }
        if (step.ordinal() >= Step.ENTER.ordinal()) check(token == instance);
        if (step == Step.CREATE) {
            check(id != null && !id.isEmpty() && id.length() <= 128);
            session = id;
        }
        if (step.ordinal() >= Step.CREATE.ordinal()) check(session.equals(id));
        check(at > last && at <= now);
        last = at;
    }

    synchronized void commit(long now) {
        check(!closed && busy && now >= last && now < end);
        busy = false;
        next++;
        if (next == Step.values().length) closed = true;
    }

    synchronized void revoke() { closed = true; }
}
