package workbench.runner;

import java.security.GeneralSecurityException;
import java.security.Signature;

/** Default build. No local-test negotiation. */
final class CarrierAdmission {
    static final byte VERSION=49;
    interface Assets { java.io.InputStream open(String name) throws java.io.IOException; }
    static void verify(Signature sig, byte[] grant, byte[] hello, long end, Assets assets)
            throws GeneralSecurityException {
        sig.update(grant,0,109);
        if (grant[4]!=VERSION || !sig.verify(grant,109,grant.length-109))
            throw new GeneralSecurityException();
    }
}
