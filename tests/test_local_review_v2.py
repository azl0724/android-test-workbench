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
    assert(!matches_certificate(data,data,BODY));
    assert(!matches_certificate(data,a,BODY-1));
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


def matrix():
    # One identical byte stream for both implementations. Keep the original
    # grant digest fixed when changing the incoming certificate, as on the Mac.
    original = records()
    yield 'baseline', original
    for i in range(646):
        changed = bytearray(original)
        changed[i] ^= 1
        yield f'byte-{i}', changed
    for tag in (b'WBC1', b'WBA2', b'WBR2'):
        yield tag.decode(), tag + original[4:]
    for offset in (0, 273):
        for start, end in ((4,12), (12,44), (44,76), (76,108), (108,140),
                           (140,144), (144,209), (209,273)):
            changed = bytearray(original)
            changed[offset+start:offset+end] = bytes(end-start)
            yield f'blank-{offset+start}', changed
    yield 'blank-grant-digest', original[:550] + bytes(32) + original[582:]


@unittest.skipUnless(all(shutil.which(tool) for tool in ('cc', 'javac', 'java')),
                     'requires C compiler and JDK')
class CrossReview(unittest.TestCase):
    def test_same_structural_verdict(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cases = dict(matrix())
            self.assertEqual(len(cases), 667)
            (root/'cases').write_bytes(b''.join(cases.values()))
            (root/'probe.c').write_text("""
#include "approval_v2.h"
#include <stdio.h>
int main(void) {
    uint8_t row[678], expected[BODY];
    FILE *input=fopen("cases","rb");
    if (!input) return 2;
    while (fread(row,1,sizeof row,input)==sizeof row) {
        const uint8_t *current=row+BODY, *grant=current+BODY;
        memcpy(expected,current,BODY);
        expected[2]='C';
        int ok=!memcmp(current,"WBA2",4) && fields(expected,BODY,expected+108)
            && matches_current(expected,current,BODY)
            && matches_certificate(expected,row,BODY)
            && matches_grant(expected,grant+GRANT,grant,GRANT);
        putchar(ok ? '1' : '0');
    }
    return fclose(input);
}
""")
            (root/'SystemClock.java').write_text("""
package android.os;
public final class SystemClock {
    public static long elapsedRealtimeNanos() { throw new AssertionError(); }
}
""")
            (root/'Probe.java').write_text("""
package workbench.runner;
import java.io.*;
class Probe {
    public static void main(String[] args) throws Exception {
        try (DataInputStream in=new DataInputStream(new FileInputStream("cases"))) {
            byte[] c=new byte[273], a=new byte[273], g=new byte[100], digest=new byte[32];
            for (int i=0; i<667; ++i) {
                in.readFully(c); in.readFully(a); in.readFully(g); in.readFully(digest);
                System.out.print(BootReviewV2.bound(c,a,g) ? '1' : '0');
            }
            if (in.read()!=-1) throw new AssertionError();
        }
    }
}
""")
            def run(*args):
                return subprocess.check_output(args, cwd=root, timeout=30).decode()
            run('cc', '-std=c11', '-I', SRC, 'probe.c', '-o', 'probe')
            run('javac', '-proc:none', '-d', '.', 'SystemClock.java',
                SRC/'BootReviewV2.java', 'Probe.java')
            native = run('./probe')
            android = run('java', '-cp', '.', 'workbench.runner.Probe')
            self.assertEqual(android, '1' + '0'*666)
            self.assertEqual(len(native), len(android))
            self.assertEqual([label for label, a, b in zip(cases, native, android) if a != b], [])
