package workbench.runner;

import static workbench.runner.RunnerLedger.Fact.*;

public final class RunnerLedgerCase {
    private static final Object runner = new Object(), server = new Object(), session = new Object();

    private static void denied(Runnable operation) {
        try { operation.run(); } catch (IllegalStateException expected) { return; }
        throw new AssertionError();
    }

    private static RunnerLedger live() {
        RunnerLedger ledger = new RunnerLedger(runner, server, 1);
        if (ledger.take(runner, ENTERED, 2, 10).session != null) throw new AssertionError();
        RunnerLedger.Reservation reservation = ledger.reserve(runner, server);
        denied(() -> ledger.reserve(runner, server));
        ledger.commit(reservation);
        denied(() -> ledger.reserve(runner, server));
        ledger.created(session, "inner", "inner", 3);
        if (!"inner".equals(ledger.take(runner, CREATED, 4, 10).session)) throw new AssertionError();
        return ledger;
    }

    public static void main(String[] args) {
        RunnerLedger ok = live();
        denied(() -> ok.reserve(runner, server));
        ok.deleting(runner, server, session, "inner");
        ok.scheduled(true, 5);
        RunnerLedger.Sample result = ok.take(runner, DELETE_SCHEDULED, 6, 10);
        if (!"inner".equals(result.session) || result.at != 5) throw new AssertionError();
        denied(() -> ok.take(runner, DELETE_SCHEDULED, 7, 10));
        denied(() -> live().deleting(new Object(), server, session, "inner"));
        denied(() -> live().deleting(runner, new Object(), session, "inner"));
        denied(() -> live().deleting(runner, server, new Object(), "inner"));
        denied(() -> live().deleting(runner, server, session, "other"));
        RunnerLedger first = new RunnerLedger(runner, server, 1);
        RunnerLedger second = new RunnerLedger(runner, server, 1);
        RunnerLedger.Reservation a = first.reserve(runner, server);
        RunnerLedger.Reservation b = second.reserve(runner, server);
        denied(() -> first.commit(b));
        denied(() -> first.commit(a));
        second.close();
        denied(() -> second.commit(b));
        denied(() -> live().take(runner, DELETE_SCHEDULED, 6, 10));
        RunnerLedger missing = live();
        missing.deleting(runner, server, session, "inner");
        denied(() -> missing.scheduled(false, 5));
        denied(() -> missing.scheduled(true, 6));
        RunnerLedger expired = new RunnerLedger(runner, server, 1);
        denied(() -> expired.take(runner, ENTERED, 2, 2));
        denied(() -> expired.take(runner, ENTERED, 3, 10));
        RunnerLedger closed = live();
        closed.close();
        denied(() -> closed.deleting(runner, server, session, "inner"));
    }
}
