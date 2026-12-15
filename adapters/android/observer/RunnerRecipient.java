package workbench.diagnostics;

import android.content.ComponentName;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.pm.InstrumentationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.os.Build;
import android.os.Process;
import android.os.SystemClock;
import android.os.UserHandle;
import java.util.HashSet;
import java.util.Map;
import java.util.function.BooleanSupplier;
import static workbench.diagnostics.HelperSample.require;

/** Observer-only pre-handoff veto. Never launches, authorizes or exports a Binder. */
public final class RunnerRecipient {
    private static final String SERVER = "io.appium.uiautomator2.server";
    private static final String TEST = SERVER + ".test";
    private static final String RUNNER = "androidx.test.runner.AndroidJUnitRunner";
    private static final String OBSERVER = "workbench.diagnostics.observer";

    private RunnerRecipient() {}

    public static void check(Context app, Map<String,Object> batch, long end, BooleanSupplier live) {
        try {
            require(Build.VERSION.SDK_INT >= 29 && OBSERVER.equals(app.getPackageName())
                    && Process.myUserHandle().equals(UserHandle.getUserHandleForUid(0)));
            PackageManager pm = app.getPackageManager();
            Map<?,?> components = (Map<?,?>) batch.get("components");
            String signer = null;
            HashSet<Integer> seenUids = new HashSet<>();
            for (String name : new String[]{OBSERVER, SERVER, TEST}) {
                current(end, live);
                PackageInfo pkg = pm.getPackageInfo(name, PackageManager.GET_SIGNING_CERTIFICATES);
                ApplicationInfo info = pkg.applicationInfo;
                int uid = info.uid;
                require(name.equals(pkg.packageName) && name.equals(info.packageName)
                        && info.enabled && (info.flags & ApplicationInfo.FLAG_INSTALLED) != 0
                        && uid >= 0 && Process.myUserHandle().equals(UserHandle.getUserHandleForUid(uid))
                        && (OBSERVER.equals(name) == (uid == Process.myUid()))
                        && pkg.sharedUserId == null && pkg.signingInfo != null);
                // Separate PM replies can each look exclusive yet reuse a UID.
                require(seenUids.add(uid));
                current(end, live);
                String[] names = pm.getPackagesForUid(uid);
                require(names != null && names.length == 1 && name.equals(names[0]));
                HelperSample.monolithic(pkg.signingInfo.hasMultipleSigners(),
                        pkg.signingInfo.hasPastSigningCertificates(), pkg.splitNames,
                        info.splitSourceDirs, info.splitPublicSourceDirs);
                Signature[] certs = pkg.signingInfo.getApkContentsSigners();
                require(certs != null && certs.length == 1);
                byte[] der = certs[0].toByteArray();
                require(der.length > 0);
                String digest = HelperSample.hex(HelperSample.sha().digest(der));
                if (OBSERVER.equals(name)) {
                    signer = digest;
                } else {
                    Map<?,?> row = (Map<?,?>) components.get(name);
                    require(digest.equals(signer) && digest.equals(row.get("signer_sha256"))
                            && Long.valueOf(pkg.getLongVersionCode()).equals(row.get("version_code")));
                }
            }
            current(end, live);
            InstrumentationInfo entry = pm.getInstrumentationInfo(new ComponentName(TEST, RUNNER), 0);
            require(TEST.equals(entry.packageName) && RUNNER.equals(entry.name)
                    && SERVER.equals(entry.targetPackage));
            current(end, live);
        } catch (PackageManager.NameNotFoundException | RuntimeException unavailable) {
            throw new IllegalStateException("runner_recipient_unconfirmed");
        }
    }

    private static void current(long end, BooleanSupplier live) {
        require(live.getAsBoolean() && !Thread.currentThread().isInterrupted()
                && SystemClock.elapsedRealtimeNanos() < end);
    }
}
