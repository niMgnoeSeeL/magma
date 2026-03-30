#!/bin/bash
set -e

##
# Pre-requirements:
# - env FUZZER: path to fuzzer work dir
# - env OUT: path to directory where artifacts are stored
##

if [ ! -d "$FUZZER/repo" ]; then
    echo "fetch.sh must be executed first."
    exit 1
fi

# Build AFL++ (source-only mode, no NYX)
cd "$FUZZER/repo"
NO_NYX=1 make source-only -j$(nproc)

# Copy AFL++ driver library to OUT (already built by AFL++)
cd "$FUZZER/repo"
cp libAFLDriver.a "$OUT/"

echo "=== AFL++ driver library copied ==="
ls -lh "$OUT/libAFLDriver.a"

echo "AFL++ built successfully"
