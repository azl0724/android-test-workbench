/* Only invoked in a new operator-owned directory. No arguments, no signing. */
#import <Foundation/Foundation.h>
#include "local_first_keys.h"

static BOOL put(int dir,const char *name,NSData *data) {
    int fd=openat(dir,name,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    if (fd<0) return NO;
    BOOL ok=write(fd,data.bytes,data.length)==(ssize_t)data.length && !fsync(fd);
    return !close(fd) && ok;
}

static BOOL create(int dir,int output,const char *name) {
    NSDictionary *attrs=@{(__bridge id)kSecAttrKeyType:(__bridge id)kSecAttrKeyTypeECSECPrimeRandom,
        (__bridge id)kSecAttrKeySizeInBits:@256,
        (__bridge id)kSecPrivateKeyAttrs:@{(__bridge id)kSecAttrIsPermanent:@NO}};
    SecKeyRef key=SecKeyCreateRandomKey((__bridge CFDictionaryRef)attrs,NULL);
    if (!key) return NO;
    NSData *point=wb_point(key);
    NSData *local=CFBridgingRelease(SecKeyCopyExternalRepresentation(key,NULL));
    CFRelease(key);
    if (!point || local.length!=97 || !put(dir,name,local)) return NO;
    SecKeyRef restored=wb_open_key(dir,name,point);
    if (!restored) return NO;
    CFRelease(restored);
    return put(output,[[NSString stringWithFormat:@"%s.pub",name] UTF8String],point);
}

int main(int argc,char **argv) {
    @autoreleasepool {
        umask(077);
        if (argc!=1 || getuid()==0) return 2;
        int root=wb_private_dir(AT_FDCWD,".");
        if (root<0 || mkdirat(root,"release-only",0700) ||
            mkdirat(root,"local-first-keys",0700) || mkdirat(root,"points",0700)) return 2;
        int r=wb_private_dir(root,"release-only"), k=wb_private_dir(root,"local-first-keys");
        int p=wb_private_dir(root,"points");
        if (r<0 || k<0 || p<0 || !create(r,p,"release") || !create(k,p,"issuer") ||
            !create(k,p,"current") || !create(k,p,"approval") ||
            fsync(r) || fsync(k) || fsync(p) || fsync(root)) return 2;
        return 0;
    }
}
