package workbench.runner;

import android.os.IBinder;
import workbench.diagnostics.ObservationAttempt;
import java.util.Map;

/** A veto only, consuming the independent observer's token-bound terminal.
 * Never creates a ticket, calls arm locally, or fabricates either helper exit.
 * Both streams must already be authenticated and from the same device boot.
 */
final class ObserverCorrelation {
    private ObserverCorrelation() {}

    static boolean finish(ObservationAttempt attempt, IBinder boundRemoteToken, String innerSession,
                          String challenge, IBinder[] tokens, String createdId, String deletedId,
                          long entered, long created, long scheduled) {
        return receipt(attempt, boundRemoteToken, innerSession, challenge, tokens, createdId,
                deletedId, entered, created, scheduled) != null;
    }

    static Map<String,Object> receipt(ObservationAttempt attempt, IBinder boundRemoteToken, String innerSession,
                          String challenge, IBinder[] tokens, String createdId, String deletedId,
                          long entered, long created, long scheduled) {
        if (attempt == null) return null;
        try {
            if (boundRemoteToken == null || tokens == null || tokens.length != 3
                    || boundRemoteToken instanceof android.os.Binder) return null;
            for (IBinder token : tokens) if (token != boundRemoteToken) return null;
            Map<String,Object> marks = attempt.terminal(boundRemoteToken);
            if (!ordered(marks, challenge, innerSession, createdId, deletedId,
                    entered, created, scheduled)) return null;
            Map<String,Object> copy = new java.util.LinkedHashMap<>(marks);
            copy.put("session", innerSession);
            copy.put("bound", entered);
            copy.put("created", created);
            copy.put("deletePrepared", scheduled);
            return java.util.Collections.unmodifiableMap(copy);
        } finally {
            attempt.close();
        }
    }

    static boolean ordered(Map<String, Object> lifetime, String challenge, String innerSession,
                           String createdId, String deletedId, long entered, long created, long scheduled) {
        if (innerSession == null || innerSession.isEmpty()
                || !innerSession.equals(createdId) || !innerSession.equals(deletedId)
                || challenge == null || lifetime == null || !challenge.equals(lifetime.get("challenge"))
                || !challenge.matches("[0-9a-f]{64}"))
            return false;
        long[] facts = {entered, created, scheduled};
        String[] marks = {"opened", "started", "deleted", "dead"};
        long previous = 0;
        for (int i = 0; i < facts.length; i++) {
            Object mark = lifetime.get(marks[i]);
            if (!(mark instanceof Long) || previous >= facts[i] || facts[i] >= (Long) mark)
                return false;
            previous = (Long) mark;
        }
        Object dead = lifetime.get(marks[3]);
        return dead instanceof Long && previous < (Long) dead;
    }
}
