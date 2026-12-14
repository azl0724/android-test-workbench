#pragma once
#include <Security/Security.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>

/* Explicit operator-directory software mode. The directory is local to this
 * deployment. No Keychain lookup, fallback, passphrase or path from the wire. */
static int wb_private_dir(int parent, const char *name) {
    int fd=openat(parent,name,O_DIRECTORY|O_NOFOLLOW|O_RDONLY|O_CLOEXEC);
    struct stat s;
    if (fd<0) return -1;
    if (!fstat(fd,&s) && S_ISDIR(s.st_mode) && s.st_uid==getuid() &&
        getuid()==geteuid() && (s.st_mode&0777)==0700) return fd;
    close(fd);
    return -1;
}

static NSData *wb_point(SecKeyRef key) {
    SecKeyRef pub=SecKeyCopyPublicKey(key);
    if (!pub) return nil;
    NSData *point=CFBridgingRelease(SecKeyCopyExternalRepresentation(pub,NULL));
    CFRelease(pub);
    return point.length==65 ? point : nil;
}

static SecKeyRef wb_open_key(int dir,const char *name,NSData *expected) {
    int fd=openat(dir,name,O_RDONLY|O_CLOEXEC|O_NONBLOCK|O_NOFOLLOW);
    if (fd<0) return NULL;
    struct stat s;
    unsigned char bytes[98]={0};
    BOOL ok=!fstat(fd,&s) && S_ISREG(s.st_mode) && s.st_uid==getuid() &&
        s.st_nlink==1 && (s.st_mode&0777)==0600 && s.st_size==97 &&
        read(fd,bytes,sizeof bytes)==97;
    close(fd);
    SecKeyRef key=NULL;
    if (ok) {
        NSDictionary *attrs=@{(__bridge id)kSecAttrKeyType:(__bridge id)kSecAttrKeyTypeECSECPrimeRandom,
            (__bridge id)kSecAttrKeyClass:(__bridge id)kSecAttrKeyClassPrivate,
            (__bridge id)kSecAttrKeySizeInBits:@256};
        NSData *data=[NSData dataWithBytes:bytes length:97];
        key=SecKeyCreateWithData((__bridge CFDataRef)data,(__bridge CFDictionaryRef)attrs,NULL);
    }
    for (size_t i=0;i<sizeof bytes;i++) ((volatile unsigned char *)bytes)[i]=0;
    if (key && ![wb_point(key) isEqualToData:expected]) { CFRelease(key); return NULL; }
    return key;
}
