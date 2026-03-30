#!/bin/bash
set -e

# Run aflplusplus_rr_instr campaigns on Magma targets
# Usage: ./run_rr_instr.sh [target] [timeout] [cpu] [program]
#
# Examples:
#   ./run_rr_instr.sh libxml2              # 10min, no CPU pinning
#   ./run_rr_instr.sh openssl 600 2        # 10min, pin to CPU 2
#   ./run_rr_instr.sh openssl 600 2 server # 10min, CPU 2, server program
#   ./run_rr_instr.sh all 300              # all targets, 5min each
#   ./run_rr_instr.sh all 300 0            # all targets, starting from CPU 0

TARGETS="${1:-all}"
TIMEOUT="${2:-600}"
CPU="${3:-}"

if [ "$TARGETS" = "all" ]; then
    TARGETS="libxml2 openssl sqlite3"
fi

# Default programs per target
get_program() {
    case "$1" in
        libxml2) echo "libxml2_xml_read_memory_fuzzer" ;;
        openssl) echo "server" ;;
        sqlite3) echo "sqlite3_fuzz" ;;
        *) echo "$1" ;;
    esac
}

for target in $TARGETS; do
    PROGRAM="${4:-$(get_program $target)}"
    NAME="rr_instr_${target}_$$"

    # Build CPU affinity flag (2 CPUs per container)
    CPU_FLAG=""
    if [ -n "$CPU" ]; then
        CPU_END=$((CPU + 1))
        CPU_FLAG="--cpuset-cpus=${CPU}-${CPU_END}"
    fi

    echo "=== Running aflplusplus_rr_instr:$target ==="
    echo "  Program: $PROGRAM"
    echo "  Timeout: ${TIMEOUT}s"
    echo "  Container: $NAME"
    [ -n "$CPU" ] && echo "  CPUs: ${CPU}-${CPU_END}"

    docker run -d --name "$NAME" \
        $CPU_FLAG \
        -e PROGRAM="$PROGRAM" \
        -e "ARGS=@@" \
        -e TIMEOUT="$TIMEOUT" \
        -e POLL=5 \
        "magma/aflplusplus_rr_instr:$target"

    echo "  Started: $NAME"
    echo ""

    # Advance CPU by 2 for next container
    if [ -n "$CPU" ]; then
        CPU=$((CPU + 2))
    fi
done

echo "=== All containers launched ==="
echo "Monitor with: docker logs -f <container_name>"
echo "Results will be in /magma_shared/ inside each container"
echo ""
echo "To collect results after completion:"
for target in $TARGETS; do
    NAME="rr_instr_${target}_$$"
    echo "  docker cp $NAME:/magma_shared/ ./results_rr_instr_$target/"
done
