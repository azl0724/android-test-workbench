package workbench.runner;

import android.content.Context;
import android.content.pm.PackageManager;
import android.content.pm.PermissionInfo;
import android.os.*;
import java.security.SecureRandom;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BooleanSupplier;
import static workbench.runner.PeerWire.*;

/** Discovery conveys no work or grant. All outbound IPC is worker-only. */
final class Discovery {
    static final String ACTION = OBSERVER + ".DISCOVER_ONCE";
    static final String PERMISSION = OBSERVER + ".permission.DISCOVER";
    static final int CHALLENGE = 0x574210, RESPONSE = 0x574211, DELIVER = 0x574212;
    static final String LAUNCH = KEY + ".launch";
    static void worker() {
        require(Looper.myLooper() != Looper.getMainLooper());
    }
    static String nonce() {
        byte[] raw = new byte[32];
        new SecureRandom().nextBytes(raw);
        StringBuilder value = new StringBuilder();
        for (byte b : raw) value.append(Integer.toHexString((b & 255) + 256).substring(1));
        return value.toString();
    }
    static String checked(String value) {
        require(value != null && value.matches("[a-f0-9]{64}"));
        return value;
    }

    static void permission(Context app) {
        worker();
        try {
            PackageManager pm = app.getPackageManager();
            PermissionInfo info = pm.getPermissionInfo(PERMISSION, 0);
            require(OBSERVER.equals(info.packageName) && PERMISSION.equals(info.name)
                    && info.protectionLevel == PermissionInfo.PROTECTION_SIGNATURE
                    && pm.checkPermission(PERMISSION, SERVER) == PackageManager.PERMISSION_GRANTED);
        } catch (PackageManager.NameNotFoundException missing) {
            throw new IllegalStateException("discovery_permission_missing");
        }
    }

    // Capture kernel identity inside the synchronous transaction. Never hand
    // Binder.getCalling* to a worker or use broadcast sender extras as identity.
    static final class Message {
        final int uid, pid;
        final String launch, r, o;
        final IBinder runner, observer, inbox;
        final long end;
        Message(Parcel in, Parcel reply, int flags, int code) {
            require(Build.VERSION.SDK_INT >= 29 && reply != null);
            envelope(in, flags, false);
            uid = Binder.getCallingUidOrThrow();
            pid = Binder.getCallingPid();
            require(pid > 0 && uid != android.os.Process.myUid());
            launch = checked(in.readString());
            r = checked(in.readString());
            o = checked(in.readString());
            runner = in.readStrongBinder();
            observer = in.readStrongBinder();
            end = in.readLong();
            inbox = code == DELIVER ? in.readStrongBinder() : null;
            require(runner != null && observer != null && in.dataAvail() == 0 && now() < end);
        }
    }

    static final class Slot<T> {
        private final AtomicReference<T> value = new AtomicReference<>();
        private final CountDownLatch received = new CountDownLatch(1);
        void put(T item) {
            require(item != null && value.compareAndSet(null, item));
            received.countDown();
        }
        T waitOnce(long end, BooleanSupplier live) throws InterruptedException {
            worker();
            while (true) {
                long left = end - now();
                require(left > 0 && live.getAsBoolean());
                if (received.await(Math.min(10000000L,left),TimeUnit.NANOSECONDS)) {
                    require(live.getAsBoolean() && now() < end);
                    return value.get();
                }
            }
        }
    }

    static void sendTo(IBinder target, int code, String launch, String r, String o,
                       IBinder runner, IBinder observer, long end, IBinder inbox,
                       BooleanSupplier live) {
        worker();
        require(target != null && !(target instanceof Binder) && target.isBinderAlive());
        Parcel out = Parcel.obtain(), reply = Parcel.obtain();
        try {
            out.writeInterfaceToken(KEY);
            out.writeString(launch); out.writeString(r); out.writeString(o);
            out.writeStrongBinder(runner); out.writeStrongBinder(observer);
            out.writeLong(end);
            if (code == DELIVER) out.writeStrongBinder(inbox);
            require(live.getAsBoolean() && now() < end && target.transact(code,out,reply,0)
                    && !reply.hasFileDescriptors());
            reply.readException();
            require(reply.readInt() == code && reply.dataAvail() == 0
                    && live.getAsBoolean() && now() < end);
        } catch (RemoteException failure) {
            throw new IllegalStateException("discovery_transport_lost");
        } finally { out.recycle(); reply.recycle(); }
    }
}
