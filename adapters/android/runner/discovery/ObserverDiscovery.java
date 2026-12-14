package workbench.runner;

import android.content.*;
import android.os.*;
import java.util.concurrent.atomic.AtomicInteger;
import static workbench.runner.PeerWire.*;
import static workbench.runner.Discovery.*;

/** Owned by the admitted inventory worker; no exported service or launch API. */
final class ObserverDiscovery extends Binder implements AutoCloseable {
    private final ObserverService.Binding binding;
    private final Context app;
    private final String launch, o = nonce();
    private final long end;
    private final AtomicInteger phase = new AtomicInteger();
    private final Slot<Bundle> offers = new Slot<>();
    private final Slot<Discovery.Message> responses = new Slot<>();
    private final BroadcastReceiver receiver = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            try {
                if (!ACTION.equals(intent.getAction()) || !OBSERVER.equals(intent.getPackage())
                        || phase.get()!=0) return;
                Bundle b = intent.getExtras();
                if (b == null || b.hasFileDescriptors() || b.size()!=3 || !launch.equals(b.getString(LAUNCH))) return;
                checked(b.getString(KEY+".r"));
                IBinder reply = b.getBinder(KEY);
                if (reply != null && !(reply instanceof Binder) && now() < end
                        && phase.compareAndSet(0,1)) offers.put(b);
            } catch (RuntimeException invalid) {
                // An untrusted broadcast never authorizes the caller.
                phase.compareAndSet(0,4);
            }
        }
    };

    private ObserverDiscovery(ObserverService.Binding owned, String correlated) {
        binding = owned;
        app = owned.discoveryContext();
        end = owned.discoveryDeadline();
        launch = checked(correlated);
    }

    @Override protected boolean onTransact(int code, Parcel in, Parcel reply, int flags) {
        require(code == RESPONSE);
        Discovery.Message m = new Discovery.Message(in,reply,flags,code);
        require(m.observer == this && m.end == end && o.equals(m.o) && launch.equals(m.launch)
                && !(m.runner instanceof Binder) && phase.compareAndSet(1,2));
        responses.put(m);
        reply.writeNoException();
        reply.writeInt(code);
        return true;
    }

    private boolean live() {
        return phase.get()<4 && binding.discoveryLive() && now()<end
                && !Thread.currentThread().isInterrupted();
    }

    // registered signals readiness to start the selected runner only. It
    // conveys neither a credential nor an inbox to another process.
    static Bundle handoff(ActivationDelivery delivery, ActivationDelivery.Observation first,
                          ActivationDelivery.Observation second, String launch, Runnable registered)
            throws InterruptedException {
        worker();
        require(Build.VERSION.SDK_INT>=29);
        ObserverService.Binding owner = delivery.takeObserved(first,second);
        try (ObserverDiscovery scope = new ObserverDiscovery(owner,launch)) {
            permission(scope.app);
            IntentFilter filter = new IntentFilter(ACTION);
            require(scope.live());
            Bundle original;
            IBinder runner;
            Throwable primary=null;
            try {
                if (Build.VERSION.SDK_INT >= 33)
                    scope.app.registerReceiver(scope.receiver,filter,PERMISSION,null,Context.RECEIVER_EXPORTED);
                else scope.app.registerReceiver(scope.receiver,filter,PERMISSION,null);
                require(scope.live());
                registered.run();
                Bundle offered = scope.offers.waitOnce(scope.end,scope::live);
                String r = checked(offered.getString(KEY+".r"));
                runner = offered.getBinder(KEY);
                sendTo(runner,CHALLENGE,launch,r,scope.o,runner,scope,scope.end,null,scope::live);
                Discovery.Message m = scope.responses.waitOnce(scope.end,scope::live);
                require(m.runner==runner && r.equals(m.r));
                verifyPeer(scope.app,OBSERVER,SERVER,m.uid,scope.end);
                permission(scope.app);
                require(scope.live() && runner.isBinderAlive() && scope.phase.compareAndSet(2,3));
                original = owner.takeRunnerArguments(first.batch,second.batch);
                verifyPeer(scope.app,OBSERVER,SERVER,m.uid,scope.end);
                owner.pinDiscovery(original,m.uid,m.pid,runner);
                require(scope.live());
                sendTo(runner,DELIVER,launch,r,scope.o,runner,scope,scope.end,
                        original.getBinder(KEY),scope::live);
                require(scope.live());
            } catch (InterruptedException | RuntimeException | Error failure) {
                primary=failure;
                throw failure;
            } finally {
                scope.close();
                try { scope.app.unregisterReceiver(scope.receiver); }
                catch (RuntimeException | Error cleanup) {
                    if (primary==null) throw cleanup;
                    if (primary!=cleanup) primary.addSuppressed(cleanup);
                }
            }
            require(runner.isBinderAlive() && owner.discoveryLive() && now()<scope.end && !Thread.currentThread().isInterrupted());
            return original;
        } catch (InterruptedException | RuntimeException | Error failure) {
            try { owner.close(); } catch (RuntimeException cleanup) { failure.addSuppressed(cleanup); }
            throw failure;
        }
    }

    @Override public void close() { phase.set(4); }
}
