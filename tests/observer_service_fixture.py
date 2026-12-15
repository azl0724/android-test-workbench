"""JVM service lifecycle model, not OS caller authentication or real inventory."""
SERVICE_API = {
    'content.pm.ApplicationInfo': '''public class ApplicationInfo {
        public static final int FLAG_INSTALLED=1;
        public int uid=42,flags=1;
        public String packageName,sourceDir;
        public String[] splitSourceDirs,splitPublicSourceDirs;
        public boolean enabled=true;
    }''',
    'content.pm.Signature': '''public class Signature {
        public byte[] toByteArray(){return new byte[]{(byte)(PackageManager.mode.equals("recipient-drift")?2:1)};}
    }''',
    'content.pm.SigningInfo': '''public class SigningInfo {
        public boolean hasMultipleSigners(){return false;}
        public boolean hasPastSigningCertificates(){return false;}
        private static final Signature signer=new Signature();
        public Signature[] getApkContentsSigners(){return new Signature[]{signer};}
        public Signature[] getSigningCertificateHistory(){return getApkContentsSigners();}
    }''',
    'content.pm.PackageInfo': '''public class PackageInfo {
        public ApplicationInfo applicationInfo=new ApplicationInfo();
        public SigningInfo signingInfo=new SigningInfo();
        public String packageName,sharedUserId;
        public String[] splitNames;
        public long lastUpdateTime=1;
        public long getLongVersionCode(){return 1;}
    }''',
    'content.pm.InstrumentationInfo': '''public class InstrumentationInfo {
        public String packageName="io.appium.uiautomator2.server.test";
        public String name="androidx.test.runner.AndroidJUnitRunner";
        public String targetPackage="io.appium.uiautomator2.server";
    }''',
    'content.pm.PackageManager': '''public class PackageManager {
        public static final int PERMISSION_GRANTED=0;
        public int checkPermission(String n,String p){return 0;}
        public PermissionInfo getPermissionInfo(String n,int f) throws NameNotFoundException {
            PermissionInfo p=new PermissionInfo(); p.name=n; return p;}
        public static String mode="";
        public static Runnable during,finalRead;
        public static int registrations;
        public InstrumentationInfo getInstrumentationInfo(android.content.ComponentName component,int flags)
                throws NameNotFoundException {
            registrations++;
            InstrumentationInfo entry=new InstrumentationInfo();
            if (!component.equals(new android.content.ComponentName(entry.packageName,entry.name)) || flags!=0)
                throw new AssertionError();
            if (mode.equals("recipient-missing")) throw new NameNotFoundException();
            if (mode.equals("recipient-target")) entry.targetPackage="other";
            if (mode.equals("recipient-class")) entry.name="other";
            if (finalRead!=null)finalRead.run();
            return entry;
        }
        public static class NameNotFoundException extends Exception {}
        public static final int GET_SIGNING_CERTIFICATES=1;
        public static int queries;
        public static Runnable hook;
        public int getPackageUid(String name,int flags){
            if (!name.equals("io.appium.uiautomator2.server")) throw new AssertionError();
            return 42;
        }
        private String currentPackage;
        public String[] getPackagesForUid(int uid){
            // Each reverse lookup agrees locally, but the combined identities conflict.
            if (mode.startsWith("recipient-collision-")) return new String[]{currentPackage};
            return new String[]{uid==42?"io.appium.uiautomator2.server":
                    uid==43?"workbench.diagnostics.observer":uid==44?"io.appium.uiautomator2.server.test":"other"};
        }
        public PackageInfo getPackageInfo(String name,int flags) throws NameNotFoundException {
            if(++queries==1 && hook!=null)hook.run();
            if (queries==13 && during!=null)during.run();
            PackageInfo p=new PackageInfo();
            if (name.endsWith(".test")) {
                p.applicationInfo.uid=44;
                if (mode.equals("recipient-uid")) p.applicationInfo.uid=42;
                if (mode.equals("recipient-signer")) p.signingInfo=null;
                if (mode.equals("recipient-mismatch")) p.signingInfo=new SigningInfo(){
                    public Signature[] getApkContentsSigners(){
                        return new Signature[]{new Signature(){public byte[] toByteArray(){return new byte[]{3};}}};
                    }
                };
            }
            if (name.equals("workbench.diagnostics.observer")) p.applicationInfo.uid=43;
            currentPackage=name;
            if (mode.equals("recipient-collision-server-test") && name.endsWith(".test"))
                p.applicationInfo.uid=42;
            if ((mode.equals("recipient-collision-observer-server") && name.endsWith(".server"))
                    || (mode.equals("recipient-collision-observer-test") && name.endsWith(".test")))
                p.applicationInfo.uid=43;
            p.packageName=p.applicationInfo.packageName=name;
            p.applicationInfo.sourceDir="/data/app/~~fixture/"+name+"-fixture/base.apk";
            return p;
        }
    }''',
    'system.StructStat': '''public class StructStat {
        public long st_dev,st_ino,st_size=1;
        public int st_mode;
        public Long st_mtim=1L,st_ctim=1L;
    }''',
    'system.OsConstants': '''public class OsConstants {
        public static int O_RDONLY=0,O_CLOEXEC=1,O_NOFOLLOW=2,O_NONBLOCK=4;
        public static boolean S_ISREG(int mode){return true;}
    }''',
    'system.Os': '''import java.io.FileDescriptor;
    public class Os {
        public static Runnable hook;
        public static int opens,closes,reads;
        public static FileDescriptor open(String path,int flags,int mode){
            if(++opens==1 && hook!=null)hook.run();
            return new FileDescriptor();
        }
        public static StructStat fstat(FileDescriptor fd){return new StructStat();}
        public static StructStat lstat(String path){return new StructStat();}
        public static int read(FileDescriptor fd,byte[] b,int offset,int count){return ++reads%2;}
        public static void close(FileDescriptor fd){closes++;}
    }''',
    'os.Looper': '''public class Looper {
        public static boolean main;
        public static Runnable hook;
        static final Looper ui=new Looper();
        public static Looper getMainLooper(){return ui;}
        public static Looper myLooper(){if(hook!=null)hook.run();return main?ui:null;}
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
        public static Runnable prepare;
        private ComponentName component;
        public android.os.Bundle extras;
        public ComponentName getComponent(){return component;}
        public Intent setComponent(ComponentName name){
            component=name;
            if (prepare!=null) prepare.run();
            return this;
        }
        public android.os.Bundle getExtras(){return extras;}
    }''',
    'content.ComponentName': '''public class ComponentName {
        private final String id;
        public ComponentName(String pkg,String name){id=pkg+"/"+name;}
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
