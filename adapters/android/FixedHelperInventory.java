package workbench.diagnostics;

import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.content.pm.SigningInfo;
import android.os.Build;
import android.os.Process;
import android.os.SystemClock;
import android.os.UserHandle;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;
import java.io.FileDescriptor;
import java.security.MessageDigest;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.function.BooleanSupplier;
import static workbench.diagnostics.HelperSample.require;

/** Library only. Invoke only within an independently authorized, current-user station.
 * No exported component, transport discovery, grant, permission change or process control.
 */
public final class FixedHelperInventory {
    private final long end;
    private final BooleanSupplier live;

    private FixedHelperInventory(long end, BooleanSupplier live) {
        this.end = end;
        this.live = live;
    }
    private static final String[] NAMES = {"io.appium.uiautomator2.server",
            "io.appium.uiautomator2.server.test", "io.appium.settings"};

    /** Only for an authenticated, transport-bound invocation. The challenge
     * correlates a read, never authenticates the caller or supplies grants. */
    public static Map<String,Object> readBound(Context context, String challenge,
                                               long budgetNanos) {
        long start = SystemClock.elapsedRealtimeNanos();
        require(budgetNanos > 0 && budgetNanos <= 15000000000L);
        return readUntil(context, challenge, Math.addExact(start, budgetNanos), () -> true);
    }

    static Map<String,Object> readUntil(Context context, String challenge, long cutoff,
                                        BooleanSupplier live) {
        require(challenge != null && challenge.matches("[0-9a-f]{64}"));
        FixedHelperInventory reader = new FixedHelperInventory(cutoff, live);
        Map<String,Object> result = new LinkedHashMap<>();
        result.put("challenge", challenge);
        result.put("components", reader.collect(context));
        reader.current();
        return Collections.unmodifiableMap(result);
    }

    private void current() {
        require(Build.VERSION.SDK_INT >= 28 && SystemClock.elapsedRealtimeNanos() < end
                && !Thread.currentThread().isInterrupted()
                && Process.myUserHandle().equals(UserHandle.getUserHandleForUid(0))
                && SystemClock.elapsedRealtimeNanos() < end && live.getAsBoolean());
    }

    private static byte[] single(Signature[] chain) {
        require(chain != null && chain.length == 1 && chain[0] != null);
        return chain[0].toByteArray();
    }

    private HelperSample sample(PackageManager pm, String name)
            throws PackageManager.NameNotFoundException {
        current();
        PackageInfo pkg = pm.getPackageInfo(name, PackageManager.GET_SIGNING_CERTIFICATES);
        current();
        ApplicationInfo app = pkg.applicationInfo;
        SigningInfo signing = pkg.signingInfo;
        require(name.equals(pkg.packageName) && app != null && name.equals(app.packageName)
                && Process.myUserHandle().equals(UserHandle.getUserHandleForUid(app.uid))
                && (app.flags & ApplicationInfo.FLAG_INSTALLED) != 0 && app.enabled
                && signing != null);
        HelperSample.monolithic(signing.hasMultipleSigners(), signing.hasPastSigningCertificates(),
                pkg.splitNames, app.splitSourceDirs, app.splitPublicSourceDirs);
        return new HelperSample(name, app.sourceDir, app.uid, pkg.getLongVersionCode(), pkg.lastUpdateTime,
                single(signing.getApkContentsSigners()), single(signing.getSigningCertificateHistory()));
    }

    private static void same(StructStat a, StructStat b) {
        require(a.st_dev == b.st_dev && a.st_ino == b.st_ino && a.st_size == b.st_size
                && a.st_mtim.equals(b.st_mtim) && a.st_ctim.equals(b.st_ctim));
    }

    private byte[] hash(String path) throws Exception {
        int flags = OsConstants.O_RDONLY | OsConstants.O_CLOEXEC
                | OsConstants.O_NOFOLLOW | OsConstants.O_NONBLOCK;
        current();
        FileDescriptor fd = Os.open(path, flags, 0);
        try {
            current();
            StructStat file = Os.fstat(fd);
            require(OsConstants.S_ISREG(file.st_mode) && file.st_size > 0 && file.st_size <= 64L*1024*1024);
            current();
            same(file, Os.lstat(path));
            MessageDigest digest = HelperSample.sha();
            byte[] buffer = new byte[65536];
            long total = 0;
            while (true) {
                current();
                int n = Os.read(fd, buffer, 0, buffer.length);
                if (n == 0) break;
                total += n;
                require(n > 0 && total <= file.st_size);
                digest.update(buffer, 0, n);
            }
            require(total == file.st_size);
            current();
            same(file, Os.fstat(fd));
            current();
            same(file, Os.lstat(path));
            return digest.digest();
        } finally {
            Os.close(fd);
        }
    }

    /** Deadline is local elapsedRealtimeNanos, not the Mac clock. Never publish a partial batch. */
    public static Map<String,Map<String,Object>> read(Context context, long deadlineNanos) {
        return new FixedHelperInventory(deadlineNanos, () -> true).collect(context);
    }

    private Map<String,Map<String,Object>> collect(Context context) {
        try {
            current();
            PackageManager pm = context.getApplicationContext().getPackageManager();
            HelperSample[] before = new HelperSample[NAMES.length];
            byte[][] digests = new byte[NAMES.length][];
            for (int i=0; i<NAMES.length; i++) before[i] = sample(pm, NAMES[i]);
            for (int i=0; i<NAMES.length; i++) digests[i] = hash(before[i].path);
            Map<String,Map<String,Object>> rows = new LinkedHashMap<>();
            for (int i=0; i<NAMES.length; i++) {
                HelperSample after = sample(pm, NAMES[i]);
                rows.put(NAMES[i], before[i].finish(after, digests[i]));
            }
            current();
            return Collections.unmodifiableMap(rows);
        } catch (Exception unavailable) {
            // Android exceptions can include installation paths. Never forward them.
            throw new IllegalStateException("helper_inventory_unconfirmed");
        }
    }
}
