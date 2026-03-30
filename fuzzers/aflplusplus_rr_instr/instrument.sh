#!/bin/bash
set -e

##
# Pre-requirements:
# - env FUZZER: path to fuzzer work dir
# - env TARGET: path to target work dir
# - env MAGMA: path to Magma support files
# - env OUT: path to directory where artifacts are stored
# - env CFLAGS and CXXFLAGS must be set to link against Magma instrumentation
##

# Set AFL++ compilers for full instrumentation
export CC="$FUZZER/repo/afl-clang-fast"
export CXX="$FUZZER/repo/afl-clang-fast++"
export AS="llvm-as"

# Use -l: flag (not absolute path) so configure's link test doesn't pull in
# AFL++ driver objects with unresolved runtime symbols. The linker only pulls
# objects that resolve pending undefined refs — configure's trivial main()
# has none, so libAFLDriver.a is skipped. But fuzz targets (which lack main)
# will correctly pull it in. libAFLDriver.a is in $OUT (copied by build.sh),
# found via LDFLAGS -L$OUT.
export LIBS="$LIBS -l:libAFLDriver.a -lstdc++"

# Build Magma instrumentation and target (same pattern as aflplusplus)
"$MAGMA/build.sh"
"$TARGET/build.sh"

# Previous approach used a custom build wrapper — kept for reference:
# chmod +x "$FUZZER/build_wrapper.sh"
# "$FUZZER/build_wrapper.sh"
