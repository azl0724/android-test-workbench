// Separate offline review target. No hardware-path includes or mode negotiation.
#ifndef WB_APPROVAL_V2_H
#define WB_APPROVAL_V2_H
#include <stdint.h>
#include <stddef.h>
#include <string.h>
enum { BODY=273, POINT=65, GRANT=100, OWNER=144, COMMIT=209 };
static int present(const uint8_t *p, size_t n) {
    uint8_t any=0;
    for (size_t i=0; i<n; i++) any |= p[i];
    return any != 0;
}
static int fields(const uint8_t *p, size_t n, const uint8_t challenge[32]) {
    if (n!=BODY || memcmp(p,"WBC2",4) || p[4]>=128 || !present(p+4,8) ||
        memcmp(p+108,challenge,32) || p[OWNER]!=4 || !present(p+OWNER+1,64)) return 0;
    for (int i=12;i<=108;i+=32) if (!present(p+i,32)) return 0;
    uint32_t ms=(uint32_t)p[140]<<24 | p[141]<<16 | p[142]<<8 | p[143];
    return ms>0 && ms<=60000 && present(p+COMMIT,32) && present(p+COMMIT+32,32);
}
static int matches_current(const uint8_t *p, const uint8_t *record, size_t n) {
    return n==BODY && !memcmp(p,"WBC2",4) && !memcmp(record,"WBA2",4)
        && !memcmp(p+4,record+4,BODY-4);
}
static int matches_certificate(const uint8_t *expected, const uint8_t *received, size_t n) {
    return n==BODY && expected!=received && !memcmp(expected,received,BODY);
}
static int matches_grant(const uint8_t *p, const uint8_t digest[32],
                         const uint8_t *g, size_t n) {
    return n==GRANT && !memcmp(g,"WBR2",4) && !memcmp(g+4,digest,32)
        && !memcmp(g+36,p+COMMIT,64);
}
#endif
