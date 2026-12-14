"""Only shape and refusal tests. No valid point, signing operation or authority."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / 'adapters/local_test'


def records():
    # Opaque structural bytes; the 65-byte field is NOT an EC point.
    cert = (b'WBC2' + (2).to_bytes(8, 'big') + bytes(range(128))
            + (60000).to_bytes(4, 'big') + b'\x04' + b'x'*64 + b'y'*64)
    digest = hashlib.sha256(cert).digest()
    current = b'WBA2' + cert[4:]
    grant = b'WBR2' + digest + cert[-64:]
    return cert + current + grant + digest


class BootReview(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root/'shape').write_bytes(records())

    def run_tool(self, *args):
        subprocess.run(args, cwd=self.root, check=True, timeout=30)

    @unittest.skipUnless(shutil.which('cc'), 'requires C compiler')
    def test_native_binding(self):
        (self.root/'test.c').write_text("""
#include "approval_v2.h"
#include <assert.h>
#include <stdio.h>
int main(void) {
    uint8_t data[678], *a=data+BODY, *g=a+BODY, *d=g+GRANT, nonce[32];
    FILE *f=fopen("shape","rb");
    assert(f && fread(data,1,sizeof data,f)==sizeof data);
    fclose(f);
    memcpy(nonce,data+108,32);
    assert(fields(data,BODY,nonce) && matches_current(data,a,BODY) && matches_grant(data,d,g,GRANT));
    assert(!fields(data,BODY-1,nonce) && !matches_grant(data,d,g,GRANT-1));
    nonce[0]^=1;
    assert(!fields(data,BODY,nonce));
    for (int i=0;i<BODY;i++) {
        a[i]^=1; assert(!matches_current(data,a,BODY)); a[i]^=1;
    }
    for (int i=0;i<GRANT;i++) {
        g[i]^=1; assert(!matches_grant(data,d,g,GRANT)); g[i]^=1;
    }
    data[143]++; assert(!fields(data,BODY,data+108));
    data[143]--; data[3]='1'; assert(!fields(data,BODY,data+108));
}
""")
        self.run_tool('cc', '-std=c11', '-I', SRC, 'test.c', '-o', 'test')
        self.run_tool('./test')

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'requires JDK')
    def test_java_binding_and_no_enrollment(self):
        (self.root/'SystemClock.java').write_text("""
package android.os;
public final class SystemClock {
    public static long elapsedRealtimeNanos() { return 100; }
}
""")
        (self.root/'Test.java').write_text("""
package workbench.runner;
import java.nio.file.*;
import java.security.GeneralSecurityException;
import java.util.Arrays;
class Test {
    public static void main(String[] args) throws Exception {
        byte[] raw=Files.readAllBytes(Paths.get("shape"));
        byte[] c=Arrays.copyOf(raw,273), a=Arrays.copyOfRange(raw,273,546);
        byte[] g=Arrays.copyOfRange(raw,546,646);
        assert BootReviewV2.bound(c,a,g);
        for (byte[] v:new byte[][]{c,a,g}) for (int i=0;i<v.length;i++) {
            v[i]^=1; assert !BootReviewV2.bound(c,a,g); v[i]^=1;
        }
        assert !BootReviewV2.bound(c,a,Arrays.copyOf(g,99));
        BootReviewV2 check=new BootReviewV2(c,1000);
        try { check.compare(raw); throw new AssertionError(); }
        catch (GeneralSecurityException e) { assert "independent_enrollment_missing".equals(e.getMessage()); }
        try { check.compare(raw); throw new AssertionError(); }
        catch (GeneralSecurityException e) { assert e.getMessage()==null; }
        c[143]++; assert !BootReviewV2.fields(c);
        c[143]--; c[3]='1'; assert !BootReviewV2.fields(c);
    }
}
""")
        self.run_tool('javac', '-proc:none', '-d', '.', 'SystemClock.java',
                      SRC/'BootReviewV2.java', 'Test.java')
        self.run_tool('java', '-ea', '-cp', '.', 'workbench.runner.Test')
