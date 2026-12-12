#pragma once
#include <math.h>
#include <stdint.h>
#include <time.h>

/* A local cap is not an upper bound on the caller's legal operation. */
static int64_t peer_wait_ns(double end, struct timespec now) {
    if (!isfinite(end)) return 0;
    double left = end - now.tv_sec - now.tv_nsec/1e9;
    if (!(left>0)) return 0;
    return (int64_t)(fmin(30.0,left)*1e9);
}
