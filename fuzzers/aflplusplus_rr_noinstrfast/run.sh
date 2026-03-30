#!/bin/bash
set -e

##
# Pre-requirements:
# - env PROGRAM: target program name
# - env ARGS: program arguments
# - env FUZZARGS: fuzzer arguments
# - env FUZZER: path to fuzzer work dir
# - env TARGET: path to target work dir
# - env OUT: path to directory where artifacts are stored
# - env SHARED: path to shared directory for results
#
# Environment variables for configuration:
# - PERIOD_RATIO: profiler sampling ratio (default: 1.0)
# - DELAYED_START: delayed start in minutes (default: 0)
# - SAMPLE_INTERVAL: RR estimation interval in seconds (default: 1)
##

PERIOD_RATIO="${PERIOD_RATIO:-1.0}"
DELAYED_START="${DELAYED_START:-0}"
SAMPLE_INTERVAL="${SAMPLE_INTERVAL:-1}"

# Setup in-memory fuzzing directories for performance
FUZZ_WORKDIR="/dev/shm/magma-fuzzing-$$"
mkdir -p "$FUZZ_WORKDIR/in" "$FUZZ_WORKDIR/out"

# Copy seeds to in-memory input dir
cp -r "$TARGET/corpus/$PROGRAM"/* "$FUZZ_WORKDIR/in/" 2>/dev/null || {
    echo "Warning: Could not copy corpus, using empty seed dir"
}

# Create config.ini for monitor_fast.py
# CRITICAL: src_regex must filter to ONLY target's source code
# This is essential for accurate residual risk estimation

# Determine target-specific base_path and src_regex
# base_path must match what was used during must_execute generation
# src_regex is applied to RELATIVE paths (after os.path.relpath from base_path)
# Since loc2bb already filters to target source, src_regex can be permissive
case "$PROGRAM" in
    libxml2*|xmllint)
        # Relative paths: parser.c, tree.c, xpath.c, etc.
        SRC_REGEX="\\.c$"
        BASE_PATH="$TARGET/repo/"
        ;;
    openssl*|asn1|bio|bn_internal|chacha|client|cmac|conf|crl|ct|dsa|dtls|ec_internal|evp|hkdf|lhash|ocsp|pem|pkcs7|poly1305|rand|rsa_internal|server|siphash|ssl|v3ext|v3name|whrlpool|x509)
        # Relative paths: ssl/pqueue.c, ssl/s3_enc.c, etc.
        SRC_REGEX="\\.c$"
        BASE_PATH="$TARGET/repo/"
        ;;
    sqlite3*)
        # Relative paths: work/sqlite3.c
        SRC_REGEX="sqlite"
        BASE_PATH="$TARGET/"
        ;;
    *)
        echo "WARNING: Unknown program $PROGRAM, using permissive src_regex"
        SRC_REGEX="\\.c$"
        BASE_PATH="$TARGET/repo/"
        ;;
esac

cat > "$FUZZ_WORKDIR/config.ini" <<EOF
[perf]
bin_path = $OUT/$PROGRAM
base_path = $BASE_PATH
src_regex = $SRC_REGEX
must_exec = $TARGET/data/must_execute-compact.pkl
EOF

echo "Source regex set to: $SRC_REGEX"

echo "=== AFL++ noinstrfast mode configuration ==="
echo "Period ratio: $PERIOD_RATIO"
echo "Delayed start: $DELAYED_START minutes"
echo "Sample interval: $SAMPLE_INTERVAL seconds"
echo "Work directory: $FUZZ_WORKDIR"
echo "Config file: $FUZZ_WORKDIR/config.ini"
echo "=========================================="

# Set AFL++ environment variables
export AFL_SKIP_CPUFREQ=1
export AFL_NO_AFFINITY=1
export AFL_NO_FASTRESUME=1
export AFL_NO_UI=1
export AFL_QUIET=1
export AFL_I_DONT_CARE_ABOUT_MISSING_CRASHES=1
export AFL_DISABLE_TRIM=1

# Start AFL++ in background
echo "Starting AFL++ fuzzer..."
"$FUZZER/repo/afl-fuzz" \
    -t 2000 -m none -Z -z -P explore \
    -i "$FUZZ_WORKDIR/in" \
    -o "$FUZZ_WORKDIR/out" \
    $FUZZARGS -- "$OUT/$PROGRAM" $ARGS > /dev/null 2>&1 &
AFL_PID=$!

echo "AFL++ started with PID: $AFL_PID"

# Wait a moment for AFL++ to initialize
sleep 2

# Check if AFL++ is still running
if ! kill -0 "$AFL_PID" 2>/dev/null; then
    echo "ERROR: AFL++ failed to start!"
    exit 1
fi

# Start monitor_fast.py with perf profiler
# Log to file for debugging
MONITOR_LOG="$FUZZ_WORKDIR/monitor.log"
echo "Starting monitor_fast.py with perf profiler..."
echo "Monitor log: $MONITOR_LOG"

# Create wrapper script in /tmp (not /dev/shm which may be noexec)
WRAPPER_SCRIPT="/tmp/monitor_wrapper_$$.sh"
cat > "$WRAPPER_SCRIPT" <<'WRAPPER_EOF'
#!/bin/bash
MONITOR_LOG="$1"
shift
echo "=== Monitor wrapper started at $(date) ===" >> "$MONITOR_LOG"
python3 "$@" >> "$MONITOR_LOG" 2>&1
EXIT_CODE=$?
echo "=== Monitor exited with code $EXIT_CODE at $(date) ===" >> "$MONITOR_LOG"
exit $EXIT_CODE
WRAPPER_EOF
chmod +x "$WRAPPER_SCRIPT"

# Launch monitor through wrapper
"$WRAPPER_SCRIPT" "$MONITOR_LOG" \
    "$FUZZER/src/profiler/monitor_fast.py" "$FUZZ_WORKDIR/config.ini" \
    --output "$FUZZ_WORKDIR/rr_output.csv" \
    --period-ratio "$PERIOD_RATIO" \
    --sample-interval "$SAMPLE_INTERVAL" \
    --fuzzer-stats "$FUZZ_WORKDIR/out/default/fuzzer_stats" \
    --ratio-check 60 \
    --ratio-tolerance 0.1 &
MON_PID=$!

echo "Monitor started with PID: $MON_PID"
echo "Monitor output will be logged to: $MONITOR_LOG"

# Wait and verify monitor is still running
echo "Verifying monitor health..."
sleep 5
if ! kill -0 "$MON_PID" 2>/dev/null; then
    echo "ERROR: monitor_fast.py exited unexpectedly!"
    echo "Last 50 lines of monitor log:"
    tail -50 "$MONITOR_LOG" 2>/dev/null || echo "Could not read log"
    echo "WARNING: Continuing without residual risk monitoring"
    MON_PID=""  # Clear PID so cleanup doesn't try to kill it
else
    echo "Monitor is running healthy"
fi

# Cleanup function
cleanup() {
    echo "Cleaning up..."

    # Kill monitor first
    if kill -0 "$MON_PID" 2>/dev/null; then
        echo "Stopping monitor..."
        kill "$MON_PID" 2>/dev/null || true
        wait "$MON_PID" 2>/dev/null || true
    fi

    # Kill AFL++
    if kill -0 "$AFL_PID" 2>/dev/null; then
        echo "Stopping AFL++..."
        kill "$AFL_PID" 2>/dev/null || true
        wait "$AFL_PID" 2>/dev/null || true
    fi

    # Copy results to $SHARED
    echo "Copying results to $SHARED..."
    mkdir -p "$SHARED/fuzzing_output" "$SHARED/residual_risk"

    # Copy AFL++ findings
    if [ -d "$FUZZ_WORKDIR/out" ]; then
        cp -r "$FUZZ_WORKDIR/out"/* "$SHARED/fuzzing_output/" 2>/dev/null || true
    fi

    # Copy residual risk data
    if [ -f "$FUZZ_WORKDIR/rr_output.csv" ]; then
        cp "$FUZZ_WORKDIR/rr_output.csv" "$SHARED/residual_risk/" 2>/dev/null || true
    fi

    # Copy monitor log for debugging
    mkdir -p "$SHARED/monitor"
    if [ -f "$FUZZ_WORKDIR/monitor.log" ]; then
        cp "$FUZZ_WORKDIR/monitor.log" "$SHARED/monitor/" 2>/dev/null || true
    fi

    # Clean up /dev/shm
    echo "Cleaning up temporary files..."
    rm -rf "$FUZZ_WORKDIR"

    echo "Cleanup complete"
}

# Set trap for cleanup on exit/interrupt
trap cleanup EXIT INT TERM

echo "Fuzzing session started. Waiting for AFL++ to complete..."
echo "Press Ctrl+C to stop."

# Wait for AFL++ to finish (or be killed by outer timeout from magma/run.sh)
# Do NOT use sleep $TIMEOUT here — magma/run.sh already wraps us with
# `timeout $TIMEOUT`, so a second sleep causes a race and can truncate the run.
echo "Campaign running. Outer timeout will manage duration."
wait "$AFL_PID" 2>/dev/null || true

# Monitor will be cleaned up by trap
echo "Fuzzing campaign completed"
