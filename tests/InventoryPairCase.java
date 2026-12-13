package workbench.diagnostics;

import java.util.Collections;
import java.util.HashMap;
import java.util.Map;

/** Project-local sequencing checks, not Android or authority evidence. */
public final class InventoryPairCase {
    private static final String A = String.join("", Collections.nCopies(64, "a"));
    private static final String B = String.join("", Collections.nCopies(64, "b"));

    static Map<String,Object> sample(String id, int value) {
        Map<String,Object> batch = new HashMap<>();
        Map<String,Integer> rows = new HashMap<>();
        rows.put("one",1); rows.put("two",2); rows.put("three",value);
        batch.put("challenge",id);
        batch.put("components",Collections.unmodifiableMap(rows));
        return Collections.unmodifiableMap(batch);
    }

    static InventoryPair first() {
        InventoryPair pair = new InventoryPair();
        pair.begin(A);
        pair.finish(A,sample(A,3));
        return pair;
    }

    static void blocked(Runnable check) {
        try { check.run(); } catch (IllegalStateException ok) { return; }
        throw new AssertionError("incomplete or repeated sample admitted");
    }

    public static void main(String[] args) {
        InventoryPair healthy = first();
        healthy.begin(B);
        healthy.finish(B,sample(B,3));
        if (!B.equals(healthy.consume())) throw new AssertionError();
        blocked(healthy::consume);
        blocked(first()::consume);
        InventoryPair replay = first();
        blocked(() -> replay.begin(A));
        blocked(() -> replay.begin(B));
        InventoryPair drift = first();
        drift.begin(B);
        blocked(() -> drift.finish(B,sample(B,4)));
        blocked(drift::consume);
        InventoryPair wrong = first();
        wrong.begin(B);
        blocked(() -> wrong.finish(A,sample(A,3)));
        InventoryPair cancelled = first();
        cancelled.begin(B);
        cancelled.close();
        blocked(() -> cancelled.finish(B,sample(B,3)));
        InventoryPair concurrent = first();
        concurrent.begin(B);
        blocked(() -> concurrent.begin(B));
        blocked(() -> concurrent.finish(B,sample(B,3)));
    }
}
