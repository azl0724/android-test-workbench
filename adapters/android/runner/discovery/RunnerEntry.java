package workbench.runner;

import android.app.Instrumentation;
import android.content.Context;
import android.content.Intent;
import android.os.*;
import java.util.concurrent.atomic.AtomicInteger;
import static workbench.runner.PeerWire.*;
import static workbench.runner.Discovery.*;

/** Fixed instrumentation worker entry. Never accept an inbox from arguments. */
public final class RunnerEntry {
    private RunnerEntry() {}

    static final class RendezvousReply extends Binder {
        final String r = nonce(), launch;
        final long limit;
        final AtomicInteger phase = new AtomicInteger();
        final Slot<Discovery.Message> challenge = new Slot<>(), delivery = new Slot<>();
        RendezvousReply(String launch, long limit) {
            this.launch = checked(launch);
            this.limit = limit;
        }
        @Override protected boolean onTransact(int code, Parcel in, Parcel reply, int flags) {
            require(code == CHALLENGE || code == DELIVER);
            Discovery.Message m = new Discovery.Message(in,reply,flags,code);
            require(m.runner == this && !(m.observer instanceof Binder) && launch.equals(m.launch)
                    && r.equals(m.r) && m.end <= limit && now() < m.end);
            if (code == CHALLENGE) {
                require(phase.compareAndSet(0,1));
                challenge.put(m);
            } else {
                require(m.inbox != null && !(m.inbox instanceof Binder) && phase.compareAndSet(2,3));
                delivery.put(m);
            }
            reply.writeNoException();
            reply.writeInt(code);
            return true;
        }
        Bundle receive(Context app) throws InterruptedException {
            Discovery.Message first = challenge.waitOnce(limit, () -> phase.get() < 4);
            verifyPeer(app,SERVER,OBSERVER,first.uid,first.end);
            require(phase.compareAndSet(1,2));
            sendTo(first.observer,RESPONSE,launch,r,first.o,this,first.observer,first.end,null,
                    () -> phase.get() == 2 || phase.get() == 3);
            Discovery.Message last = delivery.waitOnce(first.end,first.observer::isBinderAlive);
            require(last.uid == first.uid && last.pid == first.pid && last.end == first.end
                    && first.o.equals(last.o) && first.observer == last.observer);
            permission(app);
            verifyPeer(app,SERVER,OBSERVER,last.uid,last.end);
            require(last.observer.isBinderAlive() && last.inbox.isBinderAlive()
                    && !Thread.currentThread().isInterrupted() && now() < last.end
                    && phase.compareAndSet(3,4));
            Bundle result = new Bundle();
            result.putBinder(KEY,last.inbox);
            result.putLong(KEY+".end",last.end);
            return result;
        }
    }

    public static RunnerSource enter(Instrumentation runner, Object server, Bundle args)
            throws InterruptedException {
        worker();
        require(Build.VERSION.SDK_INT >= 29 && !args.containsKey(KEY));
        Context app = runner.getTargetContext();
        String launch = checked(args.getString(LAUNCH));
        String deadline = args.getString(KEY + ".deadline");
        require(deadline != null && deadline.matches("[1-9][0-9]{0,18}"));
        long limit = Long.parseLong(deadline);
        permission(app);
        RendezvousReply slot = new RendezvousReply(launch,limit);
        try {
            Bundle data = new Bundle();
            data.putBinder(KEY,slot);
            data.putString(LAUNCH,launch);
            data.putString(KEY+".r",slot.r);
            require(now() < limit && limit - now() <= 60000000000L);
            app.sendBroadcast(new Intent(ACTION).setPackage(OBSERVER).putExtras(data));
            Bundle verified = slot.receive(app);
            require(now() < limit && verified.getBinder(KEY).isBinderAlive());
            return RunnerSource.enter(runner,server,verified,slot);
        } finally { slot.phase.set(4); }
    }
}
