package workbench.runner;

import android.app.Instrumentation;
import android.os.Binder;
import android.os.Bundle;
import android.os.IBinder;
import android.os.Parcel;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import static workbench.runner.PeerWire.*;

/** The launch bundle is untrusted. HELLO exchanges no session or runner token.
 * Require an authenticated reverse call returning the identical observer Binder. */
final class RunnerLink extends Binder {
    private final Instrumentation runner;
    private final IBinder inbox;
    private final long end;
    private boolean pending = true, proved;
    private final CountDownLatch proof = new CountDownLatch(1);
    private IBinder invitation;

    RunnerLink(Instrumentation runner, Bundle args) {
        this(runner,args,null);
    }

    RunnerLink(Instrumentation runner, Bundle args, IBinder replyToken) {
        this.runner = runner;
        inbox = args.getBinder(KEY);
        end = args.getLong(KEY + ".end", 0);
        try {
            send(inbox, HELLO, this, end, replyToken, null);
            require(proof.await(Math.min(end - now(), TimeUnit.SECONDS.toNanos(5)), TimeUnit.NANOSECONDS));
            synchronized (this) { require(proved && now() < end); }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("handoff_interrupted");
        } finally {
            synchronized (this) { pending = false; }
        }
    }

    @Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) {
        if (code == DELETE_RECEIVED) {
            require(reply != null);
            envelope(data, flags, false);
            IBinder token = data.readStrongBinder();
            require(data.readLong() == end && data.readStrongBinder() == invitation);
            String session = data.readString();
            require(data.dataAvail() == 0);
            caller(runner.getTargetContext(), SERVER, OBSERVER, end);
            RunnerSource.received(this, token, session);
            reply.writeNoException();
            reply.writeInt(code);
            return true;
        }
        require(code == PROVE);
        envelope(data, flags, true);
        require(data.readStrongBinder() == inbox && data.readLong() == end);
        IBinder received = data.readStrongBinder();
        require(received != null && !(received instanceof Binder) && data.dataAvail() == 0);
        caller(runner.getTargetContext(), SERVER, OBSERVER, end);
        synchronized (this) {
            require(pending && !proved && now() < end);
            invitation = received;
            proved = true;
        }
        proof.countDown();
        return true;
    }

    void admitCreate(IBinder token) {
        send(inbox, ADMIT_CREATE, token, end, invitation, null);
    }

    void checkDeadline() { require(inbox.isBinderAlive() && now() < end); }

    long waitSlice() {
        checkDeadline();
        return Math.min(TimeUnit.MILLISECONDS.toNanos(10), end - now());
    }

    // Bounded grace for local teardown only. Never used for evidence or IPC.
    boolean cleanupTimely() { return now() - end < TimeUnit.SECONDS.toNanos(1); }

    void publish(RunnerLedger.Fact fact) {
        RunnerSource.Observation observation = RunnerSource.take(runner, fact, end);
        send(inbox, EVENT, observation.token, end, invitation, observation.sample);
    }
}
