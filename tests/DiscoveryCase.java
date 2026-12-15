package workbench.runner;
import android.os.*;
import android.content.Context;
import static workbench.runner.PeerWire.*;
import java.util.concurrent.*;

class ObserverService {
    static class Binding {
        boolean closed;
        long end = System.nanoTime()+600000000L;
        Context discoveryContext(){return new Context();}
        long discoveryDeadline(){return end;}
        boolean discoveryLive(){return !closed && !android.content.DiscoveryHook.closed;}
        void close(){closed=true;}
        Bundle takeRunnerArguments(Object a,Object b){
            Bundle bundle=new Bundle();
            bundle.putBinder(KEY,new Binder());
            return bundle;
        }
        void pinDiscovery(Bundle b,int uid,int pid,IBinder token){
            require(uid==42 && pid==2 && !(token instanceof Binder));
            if(Binder.mode.equals("withdrawn"))close();
        }
    }
}
class ActivationDelivery {
    static class Observation { Object batch; }
    ObserverService.Binding takeObserved(Observation a,Observation b){return new ObserverService.Binding();}
}
class RunnerSource {
    static int entries;
    static RunnerSource enter(android.app.Instrumentation i,Object s,Bundle b,IBinder token){
        require(Binder.self.get()==42 && token instanceof Binder && b.getBinder(KEY).isBinderAlive());
        entries++;
        return new RunnerSource();
    }
}
public class DiscoveryCase {
    public static void main(String[] argv) throws Exception {
        Binder.mode=argv[0];
        Build.VERSION.SDK_INT=34;
        SystemClock.realtime=true;
        String launch=Discovery.nonce();
        FutureTask<RunnerSource> runner = new FutureTask<>(()->{
            Binder.self.set(42);
            Bundle b=new Bundle();
            b.putString(Discovery.LAUNCH,launch);
            b.putString(KEY+".deadline",Long.toString(System.nanoTime()+800000000L));
            return RunnerEntry.enter(new android.app.Instrumentation(),new Object(),b);
        });
        boolean ok=argv[0].equals("healthy") || argv[0].equals("duplicate");
        boolean returned=false;
        try {
            ObserverDiscovery.handoff(new ActivationDelivery(),new ActivationDelivery.Observation(),
                new ActivationDelivery.Observation(),launch,()->{
                    if(argv[0].equals("double"))throw new IllegalStateException("launch_initial");
                    new Thread(runner).start();
                });
            returned=true;
        } catch(IllegalStateException failure){
            if(ok)throw failure;
            if(argv[0].equals("double") && (!failure.getMessage().equals("launch_initial")
                    || failure.getSuppressed().length!=1
                    || !"cleanup".equals(failure.getSuppressed()[0].getMessage())))throw new AssertionError();
        }
        if(returned!=ok)throw new AssertionError();
        if(argv[0].equals("unregister")){runner.get(2,TimeUnit.SECONDS);return;}
        if(!argv[0].equals("denied") && !argv[0].equals("double")) {
            try {runner.get(2,TimeUnit.SECONDS); if(!ok)throw new AssertionError();}
            catch(ExecutionException e){if(ok || !(e.getCause() instanceof IllegalStateException))throw e;}
        }
        if(Context.active!=null || RunnerSource.entries!=(ok?1:0))throw new AssertionError();
    }
}
