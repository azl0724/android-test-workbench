package workbench.runner;

import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.pm.PermissionInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.os.Binder;
import android.os.Build;
import android.os.IBinder;
import android.os.Parcel;
import android.os.Process;
import android.os.RemoteException;
import android.os.SystemClock;
import android.os.UserHandle;

/** Detached test pair only. A signer match is an extra veto, never a grant. */
final class PeerWire {
    static final String KEY = "workbench.runner.once.v1";
    static final String SERVER = "io.appium.uiautomator2.server";
    static final String OBSERVER = "workbench.diagnostics.observer";
    static final int HELLO = 0x574201, PROVE = 0x574202, EVENT = 0x574203;
    static final int ADMIT_CREATE = 0x574204, DELETE_RECEIVED = 0x574205;

    static void acknowledge(IBinder remote, IBinder token, long end, IBinder invitation, String session) {
        require(remote != null && !(remote instanceof Binder) && now() < end);
        Parcel data = Parcel.obtain(), reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(KEY);
            data.writeStrongBinder(token);
            data.writeLong(end);
            data.writeStrongBinder(invitation);
            data.writeString(session);
            require(now() < end && remote.transact(DELETE_RECEIVED, data, reply, 0)
                    && !reply.hasFileDescriptors());
            reply.readException();
            require(reply.readInt() == DELETE_RECEIVED && reply.dataAvail() == 0 && now() < end);
        } catch (RemoteException failure) {
            throw new IllegalStateException("handoff_transport_lost");
        } finally {
            data.recycle();
            reply.recycle();
        }
    }
    private static final int TF_ACCEPT_FDS = 0x10;

    static void envelope(Parcel data, int flags, boolean oneWay) {
        // libbinder's reply capability bit is not permission to carry an FD.
        require((flags & ~(IBinder.FLAG_ONEWAY | TF_ACCEPT_FDS)) == 0
                && ((flags & IBinder.FLAG_ONEWAY) != 0) == oneWay
                && !data.hasFileDescriptors());
        data.enforceInterface(KEY);
    }
    static long now() { return SystemClock.elapsedRealtimeNanos(); }
    static void require(boolean ok) {
        if (!ok) throw new IllegalStateException("handoff_unconfirmed");
    }

    private static Signature signer(PackageManager pm, String name, int uid, long end)
            throws PackageManager.NameNotFoundException {
        require(now() < end);
        String[] packages = pm.getPackagesForUid(uid);
        require(packages != null && packages.length == 1 && name.equals(packages[0]) && now() < end);
        PackageInfo info = pm.getPackageInfo(name, PackageManager.GET_SIGNING_CERTIFICATES);
        require(name.equals(info.packageName) && name.equals(info.applicationInfo.packageName)
                && info.applicationInfo.enabled && (info.applicationInfo.flags & ApplicationInfo.FLAG_INSTALLED)!=0
                && info.applicationInfo.uid == uid && info.sharedUserId == null &&
                info.signingInfo != null && !info.signingInfo.hasMultipleSigners()
                && !info.signingInfo.hasPastSigningCertificates());
        Signature[] certs = info.signingInfo.getApkContentsSigners();
        require(certs != null && certs.length == 1 && certs[0] != null);
        return certs[0];
    }

    static void caller(Context context, String local, String remote, long end) {
        require(Build.VERSION.SDK_INT >= 29 && now() < end
                && Process.myUserHandle().equals(UserHandle.getUserHandleForUid(0)));
        verifyPeer(context,local,remote,Binder.getCallingUidOrThrow(),end);
    }

    static void verifyPeer(Context context, String local, String remote, int uid, long end) {
        require(Build.VERSION.SDK_INT >= 29 && now() < end
                && Process.myUserHandle().equals(UserHandle.getUserHandleForUid(0)));
        require(uid != Process.myUid() && Process.myUserHandle().equals(UserHandle.getUserHandleForUid(uid)));
        try {
            PackageManager pm = context.getPackageManager();
            require(signer(pm, local, Process.myUid(), end).equals(signer(pm, remote, uid, end))
                    && now() < end);
            // Permission is not cached from broadcast discovery. Recheck after
            // both potentially blocking package reads, also on HELLO and ADMIT.
            String name=OBSERVER+".permission.DISCOVER";
            PermissionInfo p=pm.getPermissionInfo(name,0);
            require(name.equals(p.name) && OBSERVER.equals(p.packageName)
                    && p.protectionLevel==PermissionInfo.PROTECTION_SIGNATURE
                    && pm.checkPermission(name,SERVER)==PackageManager.PERMISSION_GRANTED
                    && now()<end);
        } catch (PackageManager.NameNotFoundException unavailable) {
            throw new IllegalStateException("handoff_identity_unconfirmed");
        }
    }

    static void send(IBinder remote, int code, IBinder token, long end, IBinder proof,
                     RunnerLedger.Sample sample) {
        require(remote != null && !(remote instanceof Binder) && now() < end);
        Parcel data = Parcel.obtain(), reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(KEY);
            data.writeStrongBinder(token);
            data.writeLong(end);
            if (code != HELLO || proof != null) data.writeStrongBinder(proof);
            if (sample != null) {
                data.writeInt(sample.fact.ordinal());
                data.writeLong(sample.at);
                data.writeString(sample.session);
            }
            if (code == HELLO || code == PROVE) {
                // No blocking call to an unverified launch argument. The only
                // proof is a separate inbound kernel-identified transaction.
                require(now() < end && remote.transact(code, data, null, IBinder.FLAG_ONEWAY));
                return;
            }
            require((code == EVENT || code == ADMIT_CREATE) && now() < end
                    && remote.transact(code, data, reply, 0) && !reply.hasFileDescriptors());
            reply.readException();
            require(reply.readInt() == code);
            if (code == ADMIT_CREATE) {
                require(reply.readStrongBinder() == token && reply.readStrongBinder() == proof
                        && reply.readLong() == end);
            }
            require(reply.dataAvail() == 0 && now() < end);
        } catch (RemoteException failure) {
            throw new IllegalStateException("handoff_transport_lost");
        } finally {
            data.recycle();
            reply.recycle();
        }
    }
}
