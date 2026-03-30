#!/bin/bash
set -e

# Build aflplusplus_rr_noinstrfast Docker images for Magma targets
# Usage: ./build_rr_noinstrfast.sh [target]
# If no target specified, builds all three.

TARGETS="${1:-libxml2 openssl sqlite3}"

cd /home/bohrok/magma

for target in $TARGETS; do
    echo "=== Building aflplusplus_rr_noinstrfast:$target ==="
    docker build \
        --build-arg fuzzer_name=aflplusplus_rr_noinstrfast \
        --build-arg target_name=$target \
        --build-arg canaries=1 \
        -t magma/aflplusplus_rr_noinstrfast:$target \
        -f docker/Dockerfile .
    echo "=== Done: aflplusplus_rr_noinstrfast:$target ==="
done
