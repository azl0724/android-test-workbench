package dev.workbench.fixture.cloneprobe;

/** An exact comparison for the one fixed file in the current Probe sandbox. */
final class MarkerGuard {
    private MarkerGuard() {}

    static boolean matches(String status, String expected, String displayed, String stored) {
        return "READY".equals(status) && expected != null
                && expected.matches("ATW[0-9a-f]{16}")
                && expected.equals(displayed) && expected.equals(stored);
    }
}
