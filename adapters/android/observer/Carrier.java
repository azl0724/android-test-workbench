package workbench.runner;

import java.io.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.interfaces.ECPublicKey;
import java.security.spec.*;
import java.util.Arrays;
import javax.crypto.KeyAgreement;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.util.function.BooleanSupplier;

/** Single-use, strict request/response duplex. No trust is granted here. */
final class Carrier {
    static final byte[] DOMAIN="workbench/carrier/1:mac:observer".getBytes(StandardCharsets.US_ASCII);
    private final byte[] inbound,outbound;
    final byte[] response,digest;
    private long count;
    private int pending=-1;
    private boolean lost;
    private final Thread worker=Thread.currentThread();
    private final BooleanSupplier current;

    static void check(boolean ok) throws IOException {
        if (!ok) throw new IOException("carrier_unconfirmed");
    }

    private static byte[] mac(byte[] key,byte[]... records) throws GeneralSecurityException {
        Mac mac=Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key,"HmacSHA256"));
        for (byte[] record:records) mac.update(record);
        return mac.doFinal();
    }

    Carrier(byte[] hello,BooleanSupplier active) throws GeneralSecurityException, IOException {
        current=active;
        check(hello.length==201 && hello[136]==4 && current.getAsBoolean());
        KeyPairGenerator gen=KeyPairGenerator.getInstance("EC");
        gen.initialize(new ECGenParameterSpec("secp256r1"));
        KeyPair pair=gen.generateKeyPair();
        ECPublicKey local=(ECPublicKey)pair.getPublic();
        byte[] der=local.getEncoded();
        int offset=der.length-65;
        check(offset==26 && der[offset]==4);
        response=new byte[97];
        new SecureRandom().nextBytes(response);
        System.arraycopy(der,offset,response,32,65);
        System.arraycopy(hello,136,der,offset,65);
        PublicKey remote=KeyFactory.getInstance("EC").generatePublic(new X509EncodedKeySpec(der));
        check(!local.equals(remote) && Arrays.equals(remote.getEncoded(),der));
        KeyAgreement ka=KeyAgreement.getInstance("ECDH");
        ka.init(pair.getPrivate());
        ka.doPhase(remote,true);
        MessageDigest sha=MessageDigest.getInstance("SHA-256");
        sha.update(DOMAIN);sha.update(hello);
        digest=sha.digest(response);
        byte[] shared=ka.generateSecret();
        check(shared.length==32);
        byte[] prk=mac(digest,shared);
        Arrays.fill(shared,(byte)0);
        inbound=mac(prk,DOMAIN,new byte[]{1,1});
        outbound=mac(prk,DOMAIN,new byte[]{2,1});
        Arrays.fill(prk,(byte)0);
        check(current.getAsBoolean());
    }

    byte[] receive(DataInputStream in,int expected) throws IOException,GeneralSecurityException {
        check(worker==Thread.currentThread() && !lost);
        lost=true;
        check(current.getAsBoolean() && pending<0 && expected>=0 && expected<=9
                && (count==0)==(expected==0));
        byte[] head=new byte[16];
        in.readFully(head);
        ByteBuffer h=ByteBuffer.wrap(head);
        check(h.getInt()==0x57424333 && h.get()==1 && h.getLong()==++count);
        int op=h.get() & 255;
        // A pre-launch close may replace the NEXT request at a record
        // boundary only. No resynchronization after a partial request.
        check(op==expected || (op==9 && (expected==4 || expected==5)));
        int length=h.getShort() & 65535;
        check(length<=4096);
        byte[] payload=new byte[length],tag=new byte[32];
        in.readFully(payload);in.readFully(tag);
        check(MessageDigest.isEqual(tag,mac(inbound,digest,head,payload)) && current.getAsBoolean());
        check(op!=9 || payload.length==0);
        pending=op;
        lost=false;
        return op==expected ? payload : null;
    }

    void reply(OutputStream out,byte[] value) throws IOException,GeneralSecurityException {
        check(worker==Thread.currentThread() && !lost);
        lost=true;
        check(pending>=0 && value.length<=4096 && current.getAsBoolean());
        byte[] frame=ByteBuffer.allocate(16+value.length).putInt(0x57424333).put((byte)2)
                .putLong(count).put((byte)pending).putShort((short)value.length).put(value).array();
        byte[] tag=mac(outbound,digest,frame);
        check(current.getAsBoolean());
        out.write(frame); out.write(tag); out.flush();
        pending=-1;
        lost=false;
    }
}
