package workbench.runner;

import android.content.Context;
import android.os.Binder;
import android.os.Bundle;
import android.os.IBinder;
import android.os.Parcel;
import workbench.diagnostics.ObservationAttempt;
import java.util.Map;
import static workbench.runner.HandoffState.Step;
import static workbench.runner.PeerWire.*;

/** Private capability owned by the independently admitted observer, never
 * registered or looked up by name. One instance per redeemed launch only. */
final class ObserverInbox extends Binder implements AutoCloseable {
    private final Context context;
    private final ObservationAttempt attempt;
    private final HandoffState gate;
    private final long end;
    // Only the HELLO callback receives this private object. A matching UID
    // with another inbox or just the original launch bundle is insufficient.
    private final Binder invitation = new Binder();
    private final IBinder[] tokens = new IBinder[3];
    private final long[] times = new long[3];
    private String created, deleted, secondChallenge;
    private IBinder callback;

    private volatile IBinder discovery;
    private int runnerUid, runnerPid;

    synchronized void pinDiscovery(int uid, int pid, IBinder token) {
        require(discovery == null && pid > 0 && token != null && !(token instanceof Binder));
        runnerUid = uid;
        runnerPid = pid;
        discovery = token;
    }

    ObserverInbox(Context owner, long deadline) {
        context = owner.getApplicationContext();
        attempt = new ObservationAttempt(context, deadline);
        end = deadline;
        gate = new HandoffState(end);
    }

    // The admitted local owner supplies both distinct measurement challenges.
    // No inventory or grant may arrive via Binder.
    Map<String,Object> inventory(boolean second, String challenge, long remainingNanos) {
        long start = now();
        return inventoryUntil(second, challenge, start + Math.min(Math.max(0, remainingNanos), end - start),
                () -> true);
    }

    Map<String,Object> inventoryUntil(boolean second, String challenge, long cutoff,
                                      java.util.function.BooleanSupplier live) {
        try {
            long at = now();
            gate.begin(second ? Step.SECOND : Step.FIRST, null, null, at, at);
            Map<String,Object> result = attempt.inventoryUntil(challenge, cutoff, live);
            if (second) secondChallenge = challenge;
            gate.commit(now());
            require(live.getAsBoolean() && now() < cutoff);
            return result;
        } catch (RuntimeException failure) {
            close();
            throw failure;
        }
    }

    Bundle issue() {
        long at = now();
        gate.begin(Step.ISSUE, null, null, at, at);
        Bundle args = new Bundle();
        args.putBinder(KEY, this);
        args.putLong(KEY + ".end", end);
        gate.commit(now());
        return args;
    }

    @Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
        try {
            require(code == HELLO || ((code == EVENT || code == ADMIT_CREATE) && reply != null));
            envelope(data, flags, code == HELLO);
            IBinder token = data.readStrongBinder();
            require(token != null && !(token instanceof Binder) && data.readLong() == end);
            caller(context, OBSERVER, SERVER, end);
            IBinder pinned = discovery;
            if (pinned != null) {
                require(Binder.getCallingUidOrThrow() == runnerUid);
                // HELLO is one-way. Only synchronous calls carry a reliable PID.
                if (code == HELLO) require(data.readStrongBinder() == pinned);
                else require(Binder.getCallingPid() == runnerPid);
            }
            if (code == HELLO) {
                require(data.dataAvail() == 0);
                long at = now();
                gate.begin(Step.HELLO, null, null, at, at);
                callback = token;
                gate.commit(now());
                send(token, PROVE, this, end, invitation, null);
                return true;
            }
            require(data.readStrongBinder() == invitation);
            if (code == ADMIT_CREATE) {
                require(data.dataAvail() == 0);
                // Linearize one grant against revoke; no Binder I/O under this lock.
                synchronized (gate) {
                    long at = now();
                    gate.begin(Step.ADMIT_CREATE, token, null, at, at);
                    gate.commit(now());
                }
                reply.writeNoException();
                reply.writeInt(code);
                reply.writeStrongBinder(token);
                reply.writeStrongBinder(invitation);
                reply.writeLong(end);
                return true;
            } else {
                int index = data.readInt();
                long at = data.readLong();
                String session = data.readString();
                require(index >= 0 && index < 3 && data.dataAvail() == 0);
                Step step = index == 0 ? Step.ENTER : index == 1 ? Step.CREATE : Step.DELETE;
                gate.begin(step, token, session, at, now());
                if (index == 0) attempt.arm(token);
                if (index == 1) created = session;
                if (index == 2) deleted = session;
                tokens[index] = token;
                times[index] = at;
            }
            gate.commit(now());
            reply.writeNoException();
            reply.writeInt(code);
            return true;
        } catch (RuntimeException failure) {
            close();
            throw new IllegalStateException("handoff_unconfirmed");
        }
    }

    // Observer-local only, never Binder methods. Inputs must come from
    // the separate authenticated inner HTTP boundary, not the event stream.
    Map<String,Object> createdReply(String session) {
        try {
            long at = now();
            gate.begin(Step.CREATED_REPLY, tokens[0], session, at, at);
            Map<String,Object> result = attempt.started(tokens[0]);
            gate.commit(now());
            return result;
        } catch (RuntimeException failure) {
            close();
            throw failure;
        }
    }

    void deletedReply(String session) {
        try {
            long at = now();
            gate.begin(Step.DELETED_REPLY, tokens[0], session, at, at);
            attempt.deleted(tokens[0]);
            gate.commit(now());
            acknowledge(callback, tokens[0], end, invitation, session);
        } catch (RuntimeException failure) {
            close();
            throw failure;
        }
    }

    boolean finish(String session) { return receipt(session) != null; }

    Map<String,Object> receipt(String session) {
        try {
            long at = now();
            gate.begin(Step.FINISH, tokens[0], session, at, at);
            Map<String,Object> result = ObserverCorrelation.receipt(attempt, tokens[0], session,
                    secondChallenge, tokens, created, deleted, times[0], times[1], times[2]);
            gate.commit(now());
            return result;
        } finally {
            close();
        }
    }

    @Override public void close() {
        gate.revoke();
        attempt.close();
    }
}
