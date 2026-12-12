package workbench.diagnostics;

import android.content.Context;
import android.content.pm.PackageManager;
import android.os.*;

public final class PeerWatchCase extends Context implements IBinder {
    private final String mode;
    private int managers, queries, links, closes;
    private PeerWatchCase(String mode) { this.mode = mode; }

    public PackageManager getPackageManager() {
        managers++;
        if (mode.equals("manager")) SystemClock.now = 100;
        return new PackageManager() {
            public int getPackageUid(String name, int flags) {
                queries++;
                if (!name.equals("io.appium.uiautomator2.server")) throw new AssertionError();
                if (mode.equals("lookup")) SystemClock.now = 100;
                if (mode.equals("subscribe")) SystemClock.now = 99;
                return 42;
            }
        };
    }
    public boolean isBinderAlive() { return true; }
    public void linkToDeath(DeathRecipient r, int flags) { links++; }
    public boolean unlinkToDeath(DeathRecipient r, int flags) { closes++; return true; }

    public static void main(String[] args) {
        String mode = args[0];
        PeerWatchCase test = new PeerWatchCase(mode);
        Build.VERSION.SDK_INT = mode.equals("api28") ? 28 : mode.equals("api29") ? 29 : 34;
        if (mode.equals("expired")) SystemClock.now = 100;
        if (mode.equals("wrong")) Binder.uid = 43;
        boolean healthy = mode.equals("api29") || mode.equals("api34");
        try (OwnedPeerWatch watch = OwnedPeerWatch.arm(test, test,
                new String(new char[64]).replace((char)0,'a'), 100)) {
            if (!healthy) throw new AssertionError();
        } catch (IllegalStateException e) {
            if (healthy || !"peer_watch_unconfirmed".equals(e.getMessage())) throw e;
        }
        int managers = mode.equals("expired") || mode.equals("api28") ? 0 : 1;
        if (test.managers != managers || test.queries != (mode.equals("manager") ? 0 : managers)
                || test.links != (healthy ? 1 : 0) || test.closes != test.links)
            throw new AssertionError(mode);
    }
}
