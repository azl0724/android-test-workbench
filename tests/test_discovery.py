"""Worker/parcel model only. No Android IPC, grants, keys, services or devices."""
import subprocess
import unittest
from pathlib import Path
import test_android_inventory as inventory
from detached_ipc_fixture import API


class DiscoveryTests(unittest.TestCase):
    def test_worker_exchange(self):
        f = inventory.InventoryTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        # The two JVM workers model two processes. Binder calls switch to
        # the receiving identity for the duration of onTransact only.
        binder = API['os.Binder'].replace('int uid=43, caller, frames', '''
            ThreadLocal<Integer> self=ThreadLocal.withInitial(()->43);
            public static ThreadLocal<Integer> from=ThreadLocal.withInitial(()->0);
            public static int frames''').replace('return caller;', 'return from.get();')
        binder = binder.replace('owner=uid','owner=self.get()').replace('uid==local','self.get()==local')
        binder = binder[:binder.index('int old=uid')] + '''
            int old=self.get(), saved=from.get();
            from.set(mode.equals("uid")?99:old);
            self.set(target.owner);
            try {
                if(mode.equals("substitute") && c==0x574211)d.q.set(4,new Binder());
                if(mode.equals("nonce") && c==0x574211)d.q.set(3,new String(new char[64]));
                if(mode.equals("late") && c==0x574212)dead=true;
                Parcel copy=Parcel.obtain();copy.q.addAll(d.q);
                boolean ok=target.onTransact(c,d,r,mode.equals("oneway")?1:16);
                if(mode.equals("duplicate") && c==0x574212){
                    try { target.onTransact(c,copy,r,16); throw new AssertionError(); }
                    catch(IllegalStateException expected) {}
                }
                return ok;
            } finally {self.set(old);from.set(saved);}
        }}}'''
        binder = binder.replace('getCallingPid(){return 2;', 'getCallingPid(){return mode.equals("pid")?0:2;')
        extra = {'os.Binder':binder,
            'os.Process':API['os.Process'].replace('Binder.uid','Binder.self.get()'),
            'os.Looper':'public class Looper {public static Looper myLooper(){return null;} public static Looper getMainLooper(){return new Looper();}}',
            'os.Bundle':'''public class Bundle extends java.util.HashMap<String,Object>{
                public boolean hasFileDescriptors(){return false;}
                public IBinder getBinder(String k){return Binder.proxy((IBinder)get(k));}
                public void putBinder(String k,IBinder b){put(k,b);}
                public String getString(String k){return (String)get(k);}
                public void putString(String k,String s){put(k,s);}
                public void putLong(String k,long v){put(k,v);}
                public long getLong(String k,long v){return (long)getOrDefault(k,v);}
            }''',
            'content.pm.PermissionInfo':'''public class PermissionInfo {
                public String name, packageName="workbench.diagnostics.observer";
                public static final int PROTECTION_SIGNATURE=2;
                public int protectionLevel=2;}''',
            'content.pm.PackageManager':API['content.pm.PackageManager'][:-1]+'''
                public static final int PERMISSION_GRANTED=0;
                public int checkPermission(String n,String p){return android.os.Binder.mode.equals("denied")?-1:0;}
                public PermissionInfo getPermissionInfo(String n,int f) throws NameNotFoundException {
                    PermissionInfo p=new PermissionInfo(); p.name=n; return p;}
            }''',
            'content.BroadcastReceiver':'public abstract class BroadcastReceiver {public abstract void onReceive(Context c,Intent i);}',
            'content.IntentFilter':'public class IntentFilter {public IntentFilter(String s){}}',
            'content.Intent':'''public class Intent {
                String a,p; android.os.Bundle b;
                public Intent(String s){a=s;} public String getAction(){return a;}
                public String getPackage(){return p;} public Intent setPackage(String s){p=s;return this;}
                public android.os.Bundle getExtras(){return b;}
                public Intent putExtras(android.os.Bundle data){b=data;return this;}
            }''',
            'content.Context':'''import android.os.Binder;
            public class Context {
                public static final int RECEIVER_EXPORTED=2;
                public static volatile BroadcastReceiver active;
                public android.content.pm.PackageManager getPackageManager(){return new android.content.pm.PackageManager();}
                public void registerReceiver(BroadcastReceiver b, IntentFilter f,String p,Object h,int... flags){
                    if(!p.equals("workbench.diagnostics.observer.permission.DISCOVER"))throw new AssertionError();
                    active=b;
                }
                public void unregisterReceiver(BroadcastReceiver b){if(b!=active)throw new AssertionError();active=null;}
                public void sendBroadcast(Intent i){
                    Binder.self.set(43);
                    try {active.onReceive(this,i);} finally {Binder.self.set(42);}
                }
            }'''}
        runner = inventory.SRC/'runner'
        subprocess.run(['javac','--release','8','-d',f.out,*f.watch_sources(True,extra),
                        runner/'PeerWire.java',runner/'RunnerLedger.java',
                        *sorted((runner/'discovery').glob('*.java')),Path(__file__).with_name('DiscoveryCase.java')],
                       check=True,timeout=30)
        for case in ('healthy','duplicate','uid','pid','certificate','oneway','substitute','nonce',
                     'late','withdrawn','denied'):
            with self.subTest(case=case):
                subprocess.run(['java','-cp',f.out,'workbench.runner.DiscoveryCase',case],check=True,timeout=6)
