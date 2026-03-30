#!/bin/bash
set -e

##
# Pre-requirements:
# - env FUZZER: path to fuzzer work dir
# - env TARGET: path to target work dir
# - env OUT: path to directory where artifacts are stored
# - env SHARED: path to directory shared with host (to store results)
# - env PROGRAM: name of program to run (should be found in $OUT)
# - env ARGS: extra arguments to pass to the program
# - env FUZZARGS: extra arguments to pass to the fuzzer
##

mkdir -p "$SHARED/findings"

# Setup in-memory fuzzing directories for performance
FUZZ_WORKDIR="/dev/shm/magma-rr-instr-$$"
mkdir -p "$FUZZ_WORKDIR/in" "$FUZZ_WORKDIR/out"

# Copy seeds to in-memory input dir
cp -r "$TARGET/corpus/$PROGRAM"/* "$FUZZ_WORKDIR/in/" 2>/dev/null || {
    echo "Warning: Could not copy corpus, using empty seed dir"
}

# Set AFL++ environment variables
export AFL_SKIP_CPUFREQ=1
export AFL_NO_AFFINITY=1
export AFL_NO_FASTRESUME=1
export AFL_I_DONT_CARE_ABOUT_MISSING_CRASHES=1
export AFL_TMPDIR="$FUZZ_WORKDIR"
export AFL_DISABLE_TRIM=1

# Set custom mutator for residual risk estimation
export AFL_CUSTOM_MUTATOR_LIBRARY="$FUZZER/repo/custom_mutators/examples/custom_post_run.so"
export AFL_CUSTOM_INFO_PROGRAM="$OUT/$PROGRAM"
export AFL_CUSTOM_INFO_PROGRAM_ARGV="$ARGS"
export AFL_CUSTOM_INFO_OUT="$FUZZ_WORKDIR/out/default"

# Cleanup: copy results to $SHARED on exit
cleanup() {
    echo "Copying results to $SHARED..."
    cp -r "$FUZZ_WORKDIR/out"/* "$SHARED/findings/" 2>/dev/null || true
    rm -rf "$FUZZ_WORKDIR"
    echo "Cleanup complete"
}
trap cleanup EXIT INT TERM

# Handle timeout: if TIMEOUT is set and > 0, use timeout command
TIMEOUT_CMD=""
if [ -n "$TIMEOUT" ] && [ "$TIMEOUT" -gt 0 ]; then
    TIMEOUT_CMD="timeout -s INT ${TIMEOUT}s"
fi

# Launch AFL++ with custom mutator
# -v 1: Enable residual risk calculation every 1 second
# -r 0: no random seed offset
$TIMEOUT_CMD "$FUZZER/repo/afl-fuzz" \
    -t 2000 \
    -m none \
    -Z \
    -z \
    -P explore \
    -v 1 \
    -r 0 \
    -i "$FUZZ_WORKDIR/in" \
    -o "$FUZZ_WORKDIR/out" \
    $FUZZARGS \
    -- "$OUT/$PROGRAM" $ARGS 2>&1
