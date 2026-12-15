package workbench.diagnostics;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.os.Build;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Library only: no APK, permission request, exported service or installation.
 * The trusted executor must supply its current-user application context under
 * the authenticated resource/lease/transport generation; never from a caller.
 */
public final class FixedLauncherIdentity {
    private static final String TARGET = "com.pengyou.cloneapp";
    private FixedLauncherIdentity() {}

    private static long code(PackageInfo p) {
        return Build.VERSION.SDK_INT >= 28 ? p.getLongVersionCode() :
                Integer.toUnsignedLong(p.versionCode);
    }

    public static Map<String,Object> read(Context currentUserContext)
            throws PackageManager.NameNotFoundException {
        PackageManager pm = currentUserContext.getPackageManager();
        PackageInfo first = pm.getPackageInfo(TARGET, 0);
        Intent launcher = new Intent(Intent.ACTION_MAIN)
                .addCategory(Intent.CATEGORY_LAUNCHER).setPackage(TARGET);
        List<ResolveInfo> matches = pm.queryIntentActivities(launcher, 0);
        if (matches.size() != 1) throw new IllegalStateException("identity_launcher_not_unique");
        ResolveInfo resolved = matches.get(0);
        if (resolved.activityInfo == null || !TARGET.equals(resolved.activityInfo.packageName)
                || !TARGET.equals(first.packageName))
            throw new IllegalStateException("identity_target_mismatch");
        CharSequence label = resolved.loadLabel(pm);
        PackageInfo last = pm.getPackageInfo(TARGET, 0);
        if (!TARGET.equals(last.packageName) || first.lastUpdateTime != last.lastUpdateTime
                || code(first) != code(last) || first.versionName == null
                || !first.versionName.equals(last.versionName))
            throw new IllegalStateException("identity_package_changed_or_unknown");
        if (label == null || label.toString().trim().isEmpty())
            throw new IllegalStateException("identity_label_unavailable");
        Map<String,Object> fields = new LinkedHashMap<>();
        fields.put("package", TARGET);
        fields.put("activity", resolved.activityInfo.name);
        fields.put("launcher_label", label.toString());
        fields.put("version_name", first.versionName);
        fields.put("version_code", code(first));
        return fields;
    }
}
