package workbench.runner;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.Signature;
import java.util.Arrays;

/** Compiled instead of, never alongside, the hardware carrier. */
final class CarrierAdmission {
    static final byte VERSION=50;

    interface Assets { java.io.InputStream open(String name) throws java.io.IOException; }
    static void verify(Signature sig, byte[] grant, byte[] hello, long end, Assets assets)
            throws GeneralSecurityException, java.io.IOException {
        if (hello.length!=201 || grant.length<383 || grant.length>1133 || grant[4]!=VERSION)
            throw new GeneralSecurityException();
        int size=grant[382]&255;
        int start=383+size;
        int length=grant.length-start+273;
        if (size<8 || size>72 || length<673 || length>865)
            throw new GeneralSecurityException();
        sig.update(grant,0,382);
        if (!sig.verify(grant,383,size)) throw new GeneralSecurityException();
        byte[] expected=Arrays.copyOfRange(grant,109,382);
        checkBinding(expected,grant,hello);
        int n=grant[start+273]&255;
        if (n<8 || n>72) throw new GeneralSecurityException();
        int pos=start+274+n;
        byte[] records=ByteBuffer.allocate(length).put(grant,start,274+n)
            .put(expected).put(grant,pos,grant.length-pos).array();
        byte[] points=new byte[130];
        try (java.io.DataInputStream src=new java.io.DataInputStream(
                assets.open("workbench/local-v2.points"))) {
            src.readFully(points);
            if (src.read()!=-1) throw new GeneralSecurityException();
        }
        try (BootReviewV2 one=new BootReviewV2(expected,end,points)) {
            one.compare(records);
        }
    }

    static void checkBinding(byte[] cert, byte[] header, byte[] hello)
            throws GeneralSecurityException {
        if (header.length<382 || hello.length!=201 || cert.length!=273)
            throw new GeneralSecurityException();
        MessageDigest hash=MessageDigest.getInstance("SHA-256");
        byte[] commitments=Arrays.copyOfRange(header,37,101);
        hash.update("workbench/software-local-test/2\0".getBytes(StandardCharsets.US_ASCII));
        byte[] prefix=ByteBuffer.allocate(108).putInt(0x57424332)
            .put(hello,64,8).put(hello,32,32).put(hash.digest(commitments)).put(hello,72,32).array();
        if (!BootReviewV2.fields(cert) || ByteBuffer.wrap(cert).getInt(140)!=60000 ||
            !MessageDigest.isEqual(prefix,Arrays.copyOf(cert,108)) ||
            !MessageDigest.isEqual(commitments,Arrays.copyOfRange(cert,209,273)))
            throw new GeneralSecurityException();
    }
}
