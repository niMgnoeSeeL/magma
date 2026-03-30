#!/bin/bash
set -e

##
# Run 24h campaigns repeatedly with automatic result collection.
# Usage: ./run_24h_repeat.sh [num_reps] [start_rep]
#
# Examples:
#   ./run_24h_repeat.sh 4       # 4 repetitions starting from rep1
#   ./run_24h_repeat.sh 4 2     # 4 repetitions starting from rep2
#   CPU_START=100 ./run_24h_repeat.sh 4  # custom CPU start
#
# Results are saved to: results/magma_24h_rep{N}/
# Each rep takes ~24h + collection overhead.
##

NUM_REPS="${1:-4}"
START_REP="${2:-1}"
RESULTS_BASE="/home/bohrok/magma/results"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WAIT_EXTRA=300  # 5 min grace period after 24h

echo "=== 24h Repeat Campaign ==="
echo "Repetitions: $NUM_REPS (rep${START_REP} to rep$((START_REP + NUM_REPS - 1)))"
echo "Results base: $RESULTS_BASE"
echo ""

# All campaigns (must match launch_all_24h.sh)
# Format: target program args suffix
CAMPAIGNS=(
    "libxml2 libxml2_xml_read_memory_fuzzer @@ libxml2_read_memory"
    "libxml2 xmllint --valid_--oldxml10_--push_--memory_@@ libxml2_xmllint"
    "openssl asn1      - openssl_asn1"
    "openssl asn1parse - openssl_asn1parse"
    "openssl bignum    - openssl_bignum"
    "openssl client    - openssl_client"
    "openssl server    @@ openssl_server"
    "openssl x509      - openssl_x509"
    "sqlite3 sqlite3_fuzz @@ sqlite3"
)

collect_results() {
    local rep_dir="$1"
    mkdir -p "$rep_dir"

    echo "Collecting results to $rep_dir ..."

    for entry in "${CAMPAIGNS[@]}"; do
        read -r target program args suffix <<< "$entry"
        for mode in instr noinstrfast; do
            local name="rr_24h_${mode}_${suffix}"
            local dest="$rep_dir/$name"
            mkdir -p "$dest"

            # Copy from /magma_shared (magma/run.sh results: monitor, log, canaries)
            docker cp "$name:/magma_shared/." "$dest/" 2>/dev/null || true

            # For noinstrfast, also copy residual_risk and fuzzing_output from run.sh cleanup
            # These go to /magma_shared via the fuzzer's run.sh cleanup trap
            # For instr, findings go to /magma_shared/findings

            echo "  Collected: $name"
        done
    done

    # Verify collected results
    local expected=18
    local collected=0
    local failed=()

    for entry in "${CAMPAIGNS[@]}"; do
        read -r target program args suffix <<< "$entry"
        for mode in instr noinstrfast; do
            local name="rr_24h_${mode}_${suffix}"
            local dest="$rep_dir/$name"

            # Check that monitor dir has data (canary snapshots)
            if [ -d "$dest/monitor" ] && [ "$(ls "$dest/monitor" 2>/dev/null | head -1)" ]; then
                collected=$((collected + 1))
            else
                failed+=("$name")
            fi
        done
    done

    echo ""
    echo "Verification: $collected/$expected campaigns collected successfully."
    if [ ${#failed[@]} -gt 0 ]; then
        echo "WARNING: The following campaigns have missing/empty results:"
        for f in "${failed[@]}"; do
            echo "  - $f"
        done
        echo ""
        echo "ABORTING: Will not proceed to next rep until this is resolved."
        echo "Containers are NOT removed. Inspect manually, then re-run with start_rep=$((rep+1))."
        exit 1
    fi

    echo "Results saved to: $rep_dir"
}

wait_for_completion() {
    local timeout_sec=$((86400 + WAIT_EXTRA))
    local start_time=$(date +%s)
    local check_interval=60

    echo "Waiting for campaigns to complete (timeout + ${WAIT_EXTRA}s grace)..."

    while true; do
        local running
        running=$(docker ps --filter 'name=rr_24h_' --format '{{.Names}}' 2>/dev/null | wc -l)

        local elapsed=$(( $(date +%s) - start_time ))
        local elapsed_h=$(( elapsed / 3600 ))
        local elapsed_m=$(( (elapsed % 3600) / 60 ))

        if [ "$running" -eq 0 ]; then
            echo "All campaigns finished. (elapsed: ${elapsed_h}h${elapsed_m}m)"
            return 0
        fi

        if [ "$elapsed" -ge "$timeout_sec" ]; then
            echo "WARNING: $running containers still running after timeout. Stopping them..."
            docker ps --filter 'name=rr_24h_' --format '{{.Names}}' | xargs -r docker stop
            sleep 10
            return 0
        fi

        printf "\r  %d containers running, elapsed: %dh%02dm" "$running" "$elapsed_h" "$elapsed_m"
        sleep "$check_interval"
    done
}

for rep in $(seq "$START_REP" $((START_REP + NUM_REPS - 1))); do
    REP_DIR="$RESULTS_BASE/magma_24h_rep${rep}"

    if [ -d "$REP_DIR" ] && [ "$(ls -A "$REP_DIR" 2>/dev/null)" ]; then
        echo "WARNING: $REP_DIR already exists and is not empty. Skipping rep${rep}."
        continue
    fi

    echo ""
    echo "============================================"
    echo "=== Starting repetition $rep / $((START_REP + NUM_REPS - 1)) ==="
    echo "=== $(date '+%F %H:%M:%S') ==="
    echo "============================================"
    echo ""

    # Launch all campaigns
    bash "$SCRIPT_DIR/launch_all_24h.sh"

    # Wait for all to finish
    wait_for_completion

    # Collect results
    collect_results "$REP_DIR"

    # Clean up containers
    echo "Removing stopped containers..."
    for entry in "${CAMPAIGNS[@]}"; do
        read -r target program args suffix <<< "$entry"
        for mode in instr noinstrfast; do
            docker rm -f "rr_24h_${mode}_${suffix}" 2>/dev/null || true
        done
    done

    echo "Rep${rep} complete: $REP_DIR"
    echo ""
done

echo "============================================"
echo "=== All repetitions complete ==="
echo "=== $(date '+%F %H:%M:%S') ==="
echo "============================================"
echo ""
echo "Results:"
for rep in $(seq "$START_REP" $((START_REP + NUM_REPS - 1))); do
    echo "  rep${rep}: $RESULTS_BASE/magma_24h_rep${rep}/"
done
echo ""
echo "Analyze with: ./analyze_results.sh results/magma_24h_rep{N}"
