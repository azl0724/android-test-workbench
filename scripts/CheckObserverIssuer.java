package workbench.runner;

/** Build only. Consume the exact asset bytes on stdin, never in argv. */
final class CheckObserverIssuer {
    public static void main(String[] args) throws Exception {
        byte[] der = System.in.readNBytes(8193);
        RedemptionProof.verifier(RedemptionProof.decode(der));
    }
}
