"""JVM service lifecycle model, not OS caller authentication or real inventory."""
SERVICE_API = {
    'os.Looper': '''public class Looper {
        public static boolean main;
        static final Looper ui=new Looper();
        public static Looper getMainLooper(){return ui;}
        public static Looper myLooper(){return main?ui:null;}
    }''',
    'content.Context': '''public class Context {
        public static final int BIND_AUTO_CREATE=1;
        public String getPackageName(){return "workbench.diagnostics.observer";}
        public Context getApplicationContext(){return this;}
        public android.content.pm.PackageManager getPackageManager(){
            return new android.content.pm.PackageManager();
        }
        public boolean bindService(Intent intent,ServiceConnection c,int flags){throw new AssertionError();}
        public void unbindService(ServiceConnection c){throw new AssertionError();}
    }''',
    'content.Intent': '''public class Intent {
        private ComponentName component;
        public android.os.Bundle extras;
        public ComponentName getComponent(){return component;}
        public Intent setComponent(ComponentName name){component=name;return this;}
        public android.os.Bundle getExtras(){return extras;}
    }''',
    'content.ComponentName': '''public class ComponentName {
        private final String id;
        public ComponentName(Context app,Class<?> type){id=app.getPackageName()+"/"+type.getName();}
        public boolean equals(Object name){
            return name instanceof ComponentName && ((ComponentName)name).id.equals(id);
        }
    }''',
    'content.ServiceConnection': '''public interface ServiceConnection {
        void onServiceConnected(ComponentName name,android.os.IBinder binder);
        void onNullBinding(ComponentName name);
        void onBindingDied(ComponentName name);
        void onServiceDisconnected(ComponentName name);
    }''',
    'app.Service': '''import android.content.*;
    public abstract class Service extends Context {
        public static final int START_NOT_STICKY=2;
        public abstract android.os.IBinder onBind(Intent i);
        public void onDestroy(){}
        public int onStartCommand(Intent i,int flags,int id){throw new AssertionError();}
        public boolean stopSelfResult(int id){return true;}
    }''',
}
