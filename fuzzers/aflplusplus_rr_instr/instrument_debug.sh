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

# Add afl_driver.o to LIBS for libFuzzer compatibility
export LIBS="$LIBS -l:afl_driver.o -lstdc++"

# Build Magma instrumentation
"$MAGMA/build.sh"

# Build target with AFL++ instrumentation (using debug build script)
chmod +x "$TARGET/build_debug.sh"
"$TARGET/build_debug.sh"
