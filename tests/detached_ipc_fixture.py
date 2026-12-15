"""Synchronous host model of parcel order and object round trips, not Android security."""
API = {
    'app.Instrumentation': '''public class Instrumentation {
        public android.content.Context getTargetContext(){return new android.content.Context();}
    }''',
    'content.pm.ApplicationInfo': '''public class ApplicationInfo {
        public static final int FLAG_INSTALLED=1;
        public int uid,flags=1; public String packageName; public boolean enabled=true;
    }''',
    'content.pm.PermissionInfo': '''public class PermissionInfo {
        public String name, packageName="workbench.diagnostics.observer";
        public static final int PROTECTION_SIGNATURE=2;
        public int protectionLevel=2;
    }''',
    'content.pm.PackageManager': '''public class PackageManager {
        public static final int PERMISSION_GRANTED=0;
        public int checkPermission(String n,String p){return android.os.Binder.mode.equals("denied")?-1:0;}
        public PermissionInfo getPermissionInfo(String n,int f) throws NameNotFoundException {
            PermissionInfo p=new PermissionInfo(); p.name=n; return p;}
        public static class NameNotFoundException extends Exception {}
        public static final int GET_SIGNING_CERTIFICATES=1;
        public int getPackageUid(String name,int flags){return 42;}
        public String[] getPackagesForUid(int uid){
            return new String[]{uid==42?"io.appium.uiautomator2.server":
                    uid==43?"workbench.diagnostics.observer":"unknown"};
        }
        public PackageInfo getPackageInfo(String name,int flags) throws NameNotFoundException {
            PackageInfo info=new PackageInfo();
            info.applicationInfo.uid=name.equals("io.appium.uiautomator2.server")?42:43;
            info.packageName=info.applicationInfo.packageName=name;
            if(name.endsWith(".server") && android.os.Binder.mode.equals("disabled"))info.applicationInfo.enabled=false;
            if(name.endsWith(".server") && android.os.Binder.mode.equals("uninstalled"))info.applicationInfo.flags=0;
            if(android.os.Binder.mode.equals("observer-denied") && android.os.Process.myUid()==43
                    && name.endsWith(".server"))android.os.Binder.mode="denied";
            if(android.os.Binder.mode.equals("last-denied") && android.os.Process.myUid()==42
                    && name.endsWith("observer"))android.os.Binder.mode="denied";
            return info;
        }
    }''',
    'content.pm.PackageInfo': '''public class PackageInfo {
        public String sharedUserId;
        public String packageName; public ApplicationInfo applicationInfo=new ApplicationInfo();
        public SigningInfo signingInfo=new SigningInfo();
    }''',
    'content.pm.Signature': 'public class Signature {}',
    'content.pm.SigningInfo': '''public class SigningInfo {
        private static final Signature one=new Signature();
        public boolean hasMultipleSigners(){return false;}
        public boolean hasPastSigningCertificates(){return false;}
        public Signature[] getApkContentsSigners(){
            return new Signature[]{android.os.Binder.mode.equals("certificate")?new Signature():one};
        }
    }''',
    'os.Process': '''public class Process {
        public static int myPid(){return 1;}
        public static int myUid(){return Binder.uid;}
        public static UserHandle myUserHandle(){return UserHandle.getUserHandleForUid(0);}
    }''',
    'os.Bundle': '''public class Bundle {
        IBinder binder; long end;
        public void putBinder(String k,IBinder value){binder=value;}
        public void putLong(String k,long value){end=value;}
        public IBinder getBinder(String k){return Binder.proxy(binder);}
        public long getLong(String k,long fallback){return end;}
    }''',
    'os.RemoteException': 'public class RemoteException extends Exception {}',
    'os.IBinder': '''public interface IBinder {
        int FLAG_ONEWAY=1;
        interface DeathRecipient {void binderDied();}
        boolean isBinderAlive();
        void linkToDeath(DeathRecipient r,int flags);
        boolean unlinkToDeath(DeathRecipient r,int flags);
        boolean transact(int code,Parcel data,Parcel reply,int flags) throws RemoteException;
    }''',
    'os.Parcel': '''public class Parcel {
        boolean fd;
        public boolean hasFileDescriptors(){return fd;}
        java.util.LinkedList<Object> q=new java.util.LinkedList<>();
        public static Parcel obtain(){return new Parcel();}
        public void recycle(){q.clear();}
        public void writeInterfaceToken(String k){q.add(k);}
        public void enforceInterface(String k){if(!k.equals(q.remove()))throw new AssertionError();}
        public void writeStrongBinder(IBinder b){q.add(b);}
        public IBinder readStrongBinder(){return Binder.proxy((IBinder)q.remove());}
        public void writeLong(long x){q.add(x);}
        public long readLong(){return (Long)q.remove();}
        public void writeInt(int x){q.add(x);}
        public int readInt(){return (Integer)q.remove();}
        public void writeString(String s){q.add(s);}
        public String readString(){return (String)q.remove();}
        public void writeNoException(){}
        public void readException(){}
        public int dataAvail(){return q.size();}
    }''',
    'os.Binder': '''public class Binder implements IBinder {
        public static int uid=43, caller, frames, admissions;
        public static String mode;
        public static Runnable beforeGrant, afterGrant;
        public static DeathRecipient listener;
        public static boolean dead;
        public static int getCallingUidOrThrow(){return caller;}
        public static int getCallingPid(){return 2;}
        final int owner=uid;
        final Remote remote=new Remote(this);
        static IBinder proxy(IBinder b){
            if(b==null)return null;
            Binder local=b instanceof Binder?(Binder)b:((Remote)b).target;
            return uid==local.owner?local:local.remote;
        }
        public boolean isBinderAlive(){return true;}
        public void linkToDeath(DeathRecipient r,int f){throw new AssertionError();}
        public boolean unlinkToDeath(DeathRecipient r,int f){throw new AssertionError();}
        protected boolean onTransact(int code,Parcel data,Parcel reply,int flags){return false;}
        public boolean transact(int c,Parcel d,Parcel r,int f){throw new AssertionError();}
        static class Remote implements IBinder {
            final Binder target;
            Remote(Binder target){this.target=target;}
            public boolean isBinderAlive(){return !dead;}
            public void linkToDeath(DeathRecipient r,int f){listener=r;}
            public boolean unlinkToDeath(DeathRecipient r,int f){listener=null;return true;}
            public boolean transact(int c,Parcel d,Parcel r,int f){
                int old=uid, prior=caller;
                String phase=c==0x574201?"hello":c==0x574202?"prove":c==0x574203?"event":"admit";
                if(mode.equals("flags-"+phase)||mode.equals("flags-all"))f|=16;
                if(mode.equals("direction-"+phase))f^=1;
                if(mode.equals("fd-"+phase)){f|=16;d.fd=true;}
                if(mode.equals("extra-"+phase))f|=32;
                if(c==0x574204){
                    admissions++;
                    if(beforeGrant!=null)beforeGrant.run();
                    if(mode.equals("wrong-token"))d.q.set(1,new Binder());
                    if(mode.equals("wrong-proof"))d.q.set(3,new Binder());
                    if(mode.equals("trailing"))d.writeInt(1);
                }
                if(c==0x574205){
                    if(mode.equals("receipt-token"))d.q.set(1,new Binder());
                    if(mode.equals("receipt-id"))d.q.set(4,"wrong");
                    if(mode.equals("receipt-late"))SystemClock.now=10000;
                }
                if(c==0x574203){
                    frames++;
                    if(mode.equals("instance") && frames==2)d.q.set(1,new Binder());
                    if(mode.equals("invitation"))d.q.set(3,new Binder());
                }
                caller=mode.equals("uid") && uid==43?99:uid;
                uid=target.owner;
                try{
                    boolean result=target.onTransact(c,d,r,f);
                    if(c==0x574204){
                        if(afterGrant!=null)afterGrant.run();
                        if(mode.equals("lost"))return false;
                        if(mode.equals("late"))SystemClock.now=10000;
                        if(mode.equals("reply-fd"))r.fd=true;
                        if(mode.equals("wrong-ack"))r.q.set(1,new Binder());
                    }
                    return result;
                }
                finally{uid=old;caller=prior;}
            }
        }
    }''',
}
