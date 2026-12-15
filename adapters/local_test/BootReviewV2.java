package workbench.runner;

import java.nio.ByteBuffer;
import java.security.AlgorithmParameters;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.PublicKey;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.security.spec.ECParameterSpec;
import java.security.spec.ECPoint;
import java.security.spec.ECPublicKeySpec;
import java.math.BigInteger;
import java.util.Arrays;
import android.os.SystemClock;

/** Explicit local-test source set only. No issuer API or mode negotiation. */
final class BootReviewV2 implements AutoCloseable {
    // Independent release inputs, never from a message or application preference.
    private final byte[] currentRoot, approvalRoot;
    private final byte[] reserved;
    private final long start, end;
    private boolean closed, spent;

    // Same authenticated attempt as Host, including the fresh record challenge.
    // Expected bytes are bound by a separate authenticated reservation digest.
    BootReviewV2(byte[] expected, long cutoff) {
        this(expected,cutoff,new byte[0]);
    }

    BootReviewV2(byte[] expected, long cutoff, byte[] sealedPoints) {
        if (sealedPoints.length!=0 && sealedPoints.length!=130) throw new IllegalArgumentException();
        currentRoot=sealedPoints.length==0 ? new byte[0] : Arrays.copyOf(sealedPoints,65);
        approvalRoot=sealedPoints.length==0 ? new byte[0] : Arrays.copyOfRange(sealedPoints,65,130);
        start = SystemClock.elapsedRealtimeNanos();
        end = cutoff;
        reserved = expected.clone();
        if (!fields(reserved) || cutoff <= start || cutoff - start > 60000000000L)
            throw new IllegalArgumentException();
    }

    private static boolean present(byte[] p, int offset, int n) {
        for (int i=0; i<n; i++) if (p[offset+i]!=0) return true;
        return false;
    }

    static boolean fields(byte[] p) {
        if (p.length!=273) return false;
        ByteBuffer b = ByteBuffer.wrap(p);
        if (b.getInt()!=0x57424332 || b.getLong()<=0 || b.getInt(140)<=0 ||
                b.getInt(140)>60000 || p[144]!=4 || !present(p,145,64)) return false;
        for (int i=12; i<=108; i+=32) if (!present(p,i,32)) return false;
        return present(p,209,32) && present(p,241,32);
    }

    static boolean bound(byte[] cert, byte[] current, byte[] grant) throws GeneralSecurityException {
        if (!fields(cert) || current.length!=273 || grant.length!=100) return false;
        byte[] record = cert.clone();
        record[2]='A';
        byte[] expected = ByteBuffer.allocate(100).putInt(0x57425232)
            .put(MessageDigest.getInstance("SHA-256").digest(cert)).put(cert,209,64).array();
        return MessageDigest.isEqual(record,current) && MessageDigest.isEqual(expected,grant);
    }

    private static void verify(byte[] point, byte[] body, byte[] signature) throws GeneralSecurityException {
        if (point.length!=65 || point[0]!=4 || signature.length<8 || signature.length>72)
            throw new GeneralSecurityException();
        AlgorithmParameters params=AlgorithmParameters.getInstance("EC");
        params.init(new ECGenParameterSpec("secp256r1"));
        ECPoint xy=new ECPoint(new BigInteger(1,Arrays.copyOfRange(point,1,33)),
                              new BigInteger(1,Arrays.copyOfRange(point,33,65)));
        PublicKey key=KeyFactory.getInstance("EC").generatePublic(
            new ECPublicKeySpec(xy,params.getParameterSpec(ECParameterSpec.class)));
        Signature check=Signature.getInstance("SHA256withECDSA");
        check.initVerify(key);
        check.update(body);
        if (!check.verify(signature)) throw new GeneralSecurityException();
    }

    private static byte[] record(ByteBuffer input, int size, byte[] key) throws GeneralSecurityException {
        byte[] body=new byte[size];
        input.get(body);
        int length=input.get() & 255;
        if (length<8 || length>72) throw new GeneralSecurityException();
        byte[] signature=new byte[length];
        input.get(signature);
        verify(key,body,signature);
        return body;
    }

    private synchronized void checkTime() throws GeneralSecurityException {
        long now=SystemClock.elapsedRealtimeNanos();
        if (closed || now>=end || now-start>=ByteBuffer.wrap(reserved).getInt(140)*1000000L)
            throw new GeneralSecurityException();
    }

    void compare(byte[] wire) throws GeneralSecurityException {
        synchronized (this) {
            if (spent || closed) throw new GeneralSecurityException();
            spent=true;
        }
        if (currentRoot.length!=65 || approvalRoot.length!=65 || Arrays.equals(currentRoot,approvalRoot))
            throw new GeneralSecurityException("independent_enrollment_missing");
        checkTime();
        if (wire==null || wire.length<673 || wire.length>865) throw new GeneralSecurityException();
        ByteBuffer input=ByteBuffer.wrap(wire.clone());
        try {
            byte[] current=record(input,273,currentRoot);
            byte[] cert=record(input,273,approvalRoot);
            byte[] owner=Arrays.copyOfRange(cert,144,209);
            if (!MessageDigest.isEqual(reserved,cert) || Arrays.equals(owner,currentRoot)
                    || Arrays.equals(owner,approvalRoot)) throw new GeneralSecurityException();
            byte[] grant=record(input,100,owner);
            if (input.hasRemaining() || !bound(cert,current,grant)) throw new GeneralSecurityException();
        } catch (java.nio.BufferUnderflowException shortInput) {
            throw new GeneralSecurityException(shortInput);
        }
        checkTime(); // comparison only, no capability
    }

    @Override public synchronized void close() { closed=true; }
}
