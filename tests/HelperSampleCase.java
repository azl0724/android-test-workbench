package workbench.diagnostics;

import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.List;
import java.util.Map;

public final class HelperSampleCase {
    static void blocked(Runnable test) {
        try {
            test.run();
            throw new AssertionError("unconfirmed measurement accepted");
        } catch (IllegalStateException expected) { }
    }

    public static void main(String[] args) throws Exception {
        String name = args[0];
        String path = "/data/app/~~abc/" + name + "-xyz/base.apk";
        long version = Long.parseLong(args[1]);
        byte[] cert = Files.readAllBytes(Paths.get(args[2]));
        byte[] digest = HelperSample.sha().digest(Files.readAllBytes(Paths.get(args[3])));
        byte[] other = cert.clone();
        other[0] ^= 1;
        HelperSample sample = new HelperSample(name, path, 10001, version, 1, cert, cert);
        HelperSample.monolithic(false, false, null, new String[0], null);
        blocked(() -> HelperSample.monolithic(true, false));
        blocked(() -> HelperSample.monolithic(false, true));
        blocked(() -> HelperSample.monolithic(false, false, null, new String[]{"split"}, null));
        blocked(() -> new HelperSample(name, path, 10001, version, 1, cert, other));
        blocked(() -> new HelperSample(name, path + "/extra", 10001, version, 1, cert, cert));
        blocked(() -> new HelperSample(name, path, 10001, -1, 1, cert, cert));
        blocked(() -> sample.finish(new HelperSample(name, path, 10001, version, 2, cert, cert), digest));
        blocked(() -> sample.finish(new HelperSample(name, path, 10002, version, 1, cert, cert), digest));
        blocked(() -> sample.finish(new HelperSample(name, path, 10001, version+1, 1, cert, cert), digest));
        blocked(() -> sample.finish(new HelperSample(name, path, 10001, version, 1, other, other), digest));
        blocked(() -> sample.finish(new HelperSample(name, path.replace("xyz","new"), 10001,
                                                     version, 1, cert, cert), digest));
        Map<String,Object> row = sample.finish(new HelperSample(name, path, 10001, version, 1, cert, cert), digest);
        if (row.size() != 3) throw new AssertionError();
        System.out.println(row.get("version_code") + " " + row.get("signer_sha256") + " "
                           + ((List<?>)row.get("installed_apk_sha256s")).get(0));
    }
}
