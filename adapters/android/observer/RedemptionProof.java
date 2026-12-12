package workbench.runner;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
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
        String algorithm;
        if (enrolled instanceof RSAPublicKey) algorithm = "SHA256withRSA";
        else if (enrolled instanceof ECPublicKey) algorithm = "SHA256withECDSA";
        else throw new GeneralSecurityException("unsupported_redemption_key");
        Signature signature = Signature.getInstance(algorithm);
        signature.initVerify(enrolled);
        signature.update(message(intentHash, reservationHash));
        if (!signature.verify(proof)) throw new GeneralSecurityException("redemption_unconfirmed");
    }
}
