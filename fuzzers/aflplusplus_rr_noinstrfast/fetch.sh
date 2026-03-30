#!/bin/bash
set -e

##
# Pre-requirements:
# - env FUZZER: path to fuzzer work dir
##

# Clone custom AFL++ fork with residual risk features
git clone --depth=1 --branch rr-bb-lv --single-branch \
    https://github.com/niMgnoeSeeL/AFLplusplus.git "$FUZZER/repo"

# Patch aflpp_driver: add magma_reset() call to reset magma_faulty between
# persistent loop iterations. Uses weak symbol so it works without magma.
sed -i '/#include "cmplog.h"/a\
\
// Magma canary reset - weak so driver works without magma linked in\
__attribute__((weak)) void magma_reset(void);' \
    $FUZZER/repo/utils/aflpp_driver/aflpp_driver.c

sed -i '/while (__afl_persistent_loop(N)) {/a\
\
      if (magma_reset) magma_reset();' \
    $FUZZER/repo/utils/aflpp_driver/aflpp_driver.c
