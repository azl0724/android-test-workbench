package workbench.runner;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.spec.InvalidKeySpecException;
import java.security.spec.X509EncodedKeySpec;
import java.security.PublicKey;
import java.security.Signature;
import java.security.interfaces.ECPublicKey;
import java.security.interfaces.RSAPublicKey;

/**
 * Detached evidence, not an activation token. The enrollment key and both
 * expected hashes belong to the independent owner, not to the wire reply.
 * No raw Mac intent, lease descriptors, Python handles or host clocks here.
 */
final class RedemptionProof {
    private RedemptionProof() {}

    // Shared by asset ingestion and the offline private build. Parsing a
    // public key does not enroll it or validate any redemption.
    static PublicKey decode(byte[] der) throws GeneralSecurityException {
        if (der == null || der.length == 0 || der.length > 8192)
            throw new InvalidKeySpecException();
        X509EncodedKeySpec spec = new X509EncodedKeySpec(der);
        PublicKey key;
        try { key = KeyFactory.getInstance("EC").generatePublic(spec); }
        catch (InvalidKeySpecException other) {
            key = KeyFactory.getInstance("RSA").generatePublic(spec);
        }
        if (!MessageDigest.isEqual(key.getEncoded(), spec.getEncoded()))
            throw new InvalidKeySpecException();
        return key;
    }

    static Signature verifier(PublicKey enrolled) throws GeneralSecurityException {
        String algorithm;
        if (enrolled instanceof RSAPublicKey && "RSA".equals(enrolled.getAlgorithm())
                && ((RSAPublicKey) enrolled).getModulus().bitLength() <= 8192)
            algorithm = "SHA256withRSA";
        else if (enrolled instanceof ECPublicKey && "EC".equals(enrolled.getAlgorithm()))
            algorithm = "SHA256withECDSA";
        else throw new GeneralSecurityException("unsupported_redemption_key");
        Signature signature = Signature.getInstance(algorithm);
        signature.initVerify(enrolled);
        return signature;
    }

    static byte[] message(String intentHash, String reservationHash) {
        if (intentHash == null || reservationHash == null
                || !intentHash.matches("[0-9a-f]{64}") || !reservationHash.matches("[0-9a-f]{64}")) {
            throw new IllegalArgumentException("invalid_redemption_binding");
        }
        return ("[\"workbench.custody-ack/1\",\"redeem\",\"" + intentHash
                + "\",\"" + reservationHash + "\"]").getBytes(StandardCharsets.US_ASCII);
    }

    // Only check the independently signed acknowledgement against the
    // owner's expected transcript. This deliberately returns no capability.
    static void verify(PublicKey enrolled, String intentHash, String reservationHash,
                       byte[] acknowledgement) throws GeneralSecurityException {
        if (acknowledgement == null || acknowledgement.length == 0 || acknowledgement.length > 1024) {
            throw new GeneralSecurityException("redemption_unconfirmed");
        }
        byte[] proof = acknowledgement.clone();
        Signature signature = verifier(enrolled);
        signature.update(message(intentHash, reservationHash));
        if (!signature.verify(proof)) throw new GeneralSecurityException("redemption_unconfirmed");
    }
}
