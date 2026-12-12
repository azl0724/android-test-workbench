package workbench.runner;

import static workbench.runner.HandoffState.Step.*;
import workbench.runner.HandoffState.Step;

/** Pure ordering checks; no Binder, disposition, ticket or device claims. */
public final class HandoffCase {
    private static final Object A = new Object(), B = new Object();

    static void denied(Runnable op) {
        try { op.run(); } catch (IllegalStateException expected) { return; }
        throw new AssertionError();
    }

    static HandoffState until(Step stop) {
        HandoffState state = new HandoffState(100);
        for (Step step : Step.values()) {
            if (step == stop) break;
            int i = step.ordinal();
            state.begin(step, i < ENTER.ordinal() ? null : A, i < CREATE.ordinal() ? null : "inner", i+1, i+1);
            state.commit(i+1);
        }
        return state;
    }

    public static void main(String[] args) throws InterruptedException {
        HandoffState complete = until(null);
        denied(() -> complete.begin(FINISH,A,"inner",20,20));
        denied(() -> until(SECOND).begin(ISSUE,null,null,20,20));
        denied(() -> until(HELLO).begin(ISSUE,null,null,20,20));
        denied(() -> until(ENTER).begin(HELLO,null,null,20,20));
        denied(() -> until(ADMIT_CREATE).begin(CREATE,A,"inner",20,20));
        denied(() -> until(ADMIT_CREATE).begin(ADMIT_CREATE,B,null,20,20));
        denied(() -> until(CREATE).begin(ADMIT_CREATE,A,null,20,20));
        denied(() -> until(CREATE).begin(CREATE,B,"inner",20,20));
        denied(() -> until(DELETE).begin(DELETE,A,"other",20,20));
        denied(() -> until(CREATED_REPLY).begin(DELETE,A,"inner",20,20));
        denied(() -> until(DELETED_REPLY).begin(FINISH,A,"inner",20,20));
        denied(() -> until(FINISH).begin(FINISH,A,"inner",20,100));
        for (Step step : Step.values()) {
            HandoffState state = until(step);
            int i = step.ordinal();
            state.begin(step, i < ENTER.ordinal() ? null : A, i < CREATE.ordinal() ? null : "inner", i+1, i+1);
            Thread revoke = new Thread(state::revoke);
            revoke.start();
            revoke.join(1000);
            if (revoke.isAlive()) throw new AssertionError();
            denied(() -> state.commit(i+2));
            denied(() -> state.begin(ISSUE,null,null,10,10));
        }
    }
}
