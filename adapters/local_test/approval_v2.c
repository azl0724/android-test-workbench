// Review-only macOS executable: never holds a signing key or returns a capability.
#include "approval_v2.h"
#include <CommonCrypto/CommonDigest.h>
#include <Security/Security.h>
#include <mach-o/dyld.h>
#include <mach/mach_time.h>
#include <stdio.h>
#include <unistd.h>

typedef struct { uint8_t current[POINT], approval[POINT]; } Roots;
// Deliberately unprovisioned. No path, argument, user defaults or env override.
static const Roots enrollment;

static int system_images(void) {
    uint32_t count=_dyld_image_count();
    for (uint32_t i=0;i<count;i++) {
        if (_dyld_get_image_header(i)==_dyld_get_image_header(0)) continue;
        const char *p=_dyld_get_image_name(i);
        if (!p || (strncmp(p,"/usr/lib/",9) && strncmp(p,"/System/Library/",16))
            || strstr(p,"/../")) return 0;
    }
    printf("loaded_images=%u system_paths_only (not DR)\n",count);
    return count>1 && count==_dyld_image_count();
}

static int verify(const uint8_t point[POINT], const uint8_t *msg, size_t n,
                  const uint8_t *sig, size_t len) {
    if (point[0]!=4 || len<8 || len>72) return 0;
    const void *keys[]={kSecAttrKeyType,kSecAttrKeyClass};
    const void *values[]={kSecAttrKeyTypeECSECPrimeRandom,kSecAttrKeyClassPublic};
    CFDictionaryRef attrs=CFDictionaryCreate(NULL,keys,values,2,
        &kCFTypeDictionaryKeyCallBacks,&kCFTypeDictionaryValueCallBacks);
    CFDataRef bytes=CFDataCreate(NULL,point,POINT);
    SecKeyRef key=attrs && bytes ? SecKeyCreateWithData(bytes,attrs,NULL) : NULL;
    CFDataRef body=CFDataCreate(NULL,msg,n), proof=CFDataCreate(NULL,sig,len);
    int ok=key && body && proof && SecKeyVerifySignature(key,
        kSecKeyAlgorithmECDSASignatureMessageX962SHA256,body,proof,NULL);
    if (key) CFRelease(key);
    if (body) CFRelease(body);
    if (proof) CFRelease(proof);
    if (bytes) CFRelease(bytes);
    if (attrs) CFRelease(attrs);
    return ok;
}

// Three bounded records: fixed body, one unsigned length, DER signature.
static int read_record(FILE *f, uint8_t *body, size_t n, const uint8_t key[POINT]) {
    uint8_t sig[72];
    if (fread(body,1,n,f)!=n) return 0;
    int len=fgetc(f);
    return len>=8 && len<=72 && fread(sig,1,len,f)==(size_t)len &&
        verify(key,body,n,sig,len);
}

static uint64_t clock_ns(void) {
    mach_timebase_info_data_t scale;
    if (mach_timebase_info(&scale)!=KERN_SUCCESS || !scale.denom) _exit(2);
    return (uint64_t)((__uint128_t)mach_continuous_time()*scale.numer/scale.denom);
}

static void hex(const uint8_t *p, char out[65]) {
    for (int i=0;i<32;i++) snprintf(out+2*i,3,"%02x",p[i]);
}

// This is a local human comparison, NOT the independent authorization.
// Only a matching, separately issued WBA2 may reach this point.
static int review(const Roots *roots) {
    uint8_t challenge[32], current[BODY], expected[BODY], received[BODY], grant[GRANT], digest[32];
    uint64_t start=clock_ns();
    if (SecRandomCopyBytes(kSecRandomDefault,32,challenge)!=errSecSuccess) return 0;
    char text[65];
    hex(challenge,text);
    printf("current_record_challenge=%s\n",text);
    fflush(stdout);
    if (!read_record(stdin,current,BODY,roots->current) || memcmp(current,"WBA2",4)) return 0;
    // Reconstruct the sole permissible certificate BEFORE the manual review.
    memcpy(expected,current,BODY);
    expected[2]='C';
    if (!matches_current(expected,current,BODY) || !fields(expected,BODY,challenge) ||
        !memcmp(expected+OWNER,roots->current,POINT) ||
        !memcmp(expected+OWNER,roots->approval,POINT)) return 0;
    uint64_t ms=(uint64_t)expected[140]<<24 | expected[141]<<16 | expected[142]<<8 | expected[143];
    uint64_t end=start+ms*1000000;
    CC_SHA256(expected,BODY,digest);
    if (clock_ns()>=end) return 0;
    FILE *tty=fopen("/dev/tty","r+");
    if (!tty) return 0;
    char answer[68];
    hex(expected+12,text);
    fprintf(tty,"Local review only. Manifest SHA256: %s\n",text);
    hex(expected+44,text);
    fprintf(tty,"Scope SHA256: %s\nEnter certificate SHA256 from independent record: ",text);
    fflush(tty);
    hex(digest,text);
    int ok=fgets(answer,sizeof answer,tty) && strlen(answer)==65 && answer[64]=='\n'
        && !memcmp(answer,text,64);
    fclose(tty);
    if (!ok || !system_images() || clock_ns()>=end) return 0;
    // Only the independently approved boot key can certify this single body.
    if (!read_record(stdin,received,BODY,roots->approval) ||
        !matches_certificate(expected,received,BODY) || clock_ns()>=end ||
        !read_record(stdin,grant,GRANT,expected+OWNER) || fgetc(stdin)!=EOF ||
        ferror(stdin) || !matches_grant(expected,digest,grant,GRANT)) return 0;
    return system_images() && clock_ns()<end;
}

int main(int argc, char **argv) {
    if (argc!=2 || strcmp(argv[1],"--review-software-local-test-v2")) return 2;
    if (!system_images()) return 2;
    if (enrollment.current[0]!=4 || enrollment.approval[0]!=4 ||
        !memcmp(enrollment.current,enrollment.approval,POINT)) {
        fputs("independent_enrollment_missing\n",stderr);
        return 2;
    }
    alarm(60);
    if (!review(&enrollment)) return 2;
    puts("comparison only; not authorized");
    return 0;
}
