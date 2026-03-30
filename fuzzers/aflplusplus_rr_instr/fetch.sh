#!/bin/bash
set -e

##
# Pre-requirements:
# - env FUZZER: path to fuzzer work dir
##

# Clone custom AFL++ fork with residual risk features
git clone --depth=1 --branch rr-bb-lv --single-branch \
    https://github.com/niMgnoeSeeL/AFLplusplus.git "$FUZZER/repo"

# Patch aflpp_driver: make main/LLVMFuzzerTestOneInput weak so that
# configure test programs (which define their own main) can link when
# libAFLDriver.a is in LIBS.
sed -i '{s/^int main/__attribute__((weak)) &/}' $FUZZER/repo/utils/aflpp_driver/aflpp_driver.c
sed -i '{s/^int LLVMFuzzerTestOneInput/__attribute__((weak)) &/}' $FUZZER/repo/utils/aflpp_driver/aflpp_driver.c
cat >> $FUZZER/repo/utils/aflpp_driver/aflpp_driver.c << EOF
__attribute__((weak))
int LLVMFuzzerTestOneInput(const uint8_t *Data, size_t Size)
{
  return 0;
}
EOF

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
