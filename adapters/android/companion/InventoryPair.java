package workbench.diagnostics;

import java.util.Map;
import static workbench.diagnostics.HelperSample.require;

/** One ticket, two independent Android samples, at most one handoff.
 * Only the immutable output of FixedHelperInventory.readBound enters here.
 */
final class InventoryPair {
    private String first, second;
    private Object components;
    private String pending;
    private boolean spent;

    synchronized void begin(String challenge) {
        boolean available = !spent && pending == null && second == null;
        spent = true;
        require(available && challenge != null && challenge.matches("[0-9a-f]{64}")
                && !challenge.equals(first));
        pending = challenge;
        spent = false;
    }

    synchronized void finish(String challenge, Map<String,Object> batch) {
        boolean available = pending != null && pending.equals(challenge) && !spent;
        spent = true;
        require(available && batch.size() == 2 && challenge.equals(batch.get("challenge"))
                && batch.get("components") instanceof Map
                && ((Map<?,?>) batch.get("components")).size() == 3);
        if (first == null) {
            first = challenge;
            components = batch.get("components");
        } else {
            require(components.equals(batch.get("components")));
            second = challenge;
        }
        pending = null;
        spent = false;
    }

    synchronized String consume() {
        boolean complete = !spent && pending == null && second != null;
        spent = true;
        components = null;
        require(complete);
        return second;
    }

    synchronized void close() {
        spent = true;
        components = null;
    }
}
