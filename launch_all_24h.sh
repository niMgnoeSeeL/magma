#!/bin/bash
set -e

##
# Launch ALL 24h campaigns matching magma_24h_results:
#   libxml2:  read_memory, xmllint
#   openssl:  asn1, asn1parse, bignum, client, server, x509
#   sqlite3:  sqlite3_fuzz
# Each target × 2 modes (instr, noinstrfast) = 18 campaigns total
##

TIMEOUT=86400   # 24 hours
POLL=30         # canary snapshot every 30s
CPU_START="${CPU_START:-144}"

# --- Campaign definitions: target program args suffix ---
# args: use "-" for no ARGS (stdin-based fuzzers)
CAMPAIGNS=(
    # libxml2
    "libxml2 libxml2_xml_read_memory_fuzzer @@ libxml2_read_memory"
    "libxml2 xmllint --valid_--oldxml10_--push_--memory_@@ libxml2_xmllint"
    # openssl
    "openssl asn1      - openssl_asn1"
    "openssl asn1parse - openssl_asn1parse"
    "openssl bignum    - openssl_bignum"
    "openssl client    - openssl_client"
    "openssl server    @@ openssl_server"
    "openssl x509      - openssl_x509"
    # sqlite3
    "sqlite3 sqlite3_fuzz @@ sqlite3"
)

echo "=== Launching ALL 24h Campaigns ==="
echo "Total: ${#CAMPAIGNS[@]} targets × 2 modes = $((${#CAMPAIGNS[@]} * 2)) containers"
echo "Timeout: ${TIMEOUT}s (24h)  Poll: ${POLL}s"
echo "CPU start: $CPU_START"
echo ""

idx=0
launched=0

for entry in "${CAMPAIGNS[@]}"; do
    read -r target program args suffix <<< "$entry"

    # Decode args: "-" means no ARGS, underscores become spaces
    if [ "$args" = "-" ]; then
        args=""
    else
        args="${args//_/ }"
    fi

    for mode in instr noinstrfast; do
        cpu1=$((CPU_START + idx * 2))
        cpu2=$((cpu1 + 1))
        name="rr_24h_${mode}_${suffix}"
        image="magma/aflplusplus_rr_${mode}:${target}"

        # Check image exists
        if ! docker image inspect "$image" > /dev/null 2>&1; then
            echo "SKIP: Image $image not found"
            idx=$((idx + 1))
            continue
        fi

        # Remove stale container with same name
        docker rm -f "$name" 2>/dev/null || true

        EXTRA_FLAGS=""
        if [ "$mode" = "noinstrfast" ]; then
            EXTRA_FLAGS="--cap-add SYS_ADMIN --cap-add SYS_PTRACE --cap-add PERFMON --cap-add IPC_LOCK --security-opt seccomp=unconfined --ulimit memlock=-1:-1"
        fi

        ARGS_FLAGS=()
        if [ -n "$args" ]; then
            ARGS_FLAGS=(-e "ARGS=$args")
        fi

        echo "Launching $name (CPUs: ${cpu1},${cpu2}, ARGS: ${args:-(none)})..."
        docker run -d \
            --name "$name" \
            --cpuset-cpus="${cpu1},${cpu2}" \
            --shm-size=512m \
            $EXTRA_FLAGS \
            -e TIMEOUT="$TIMEOUT" \
            -e POLL="$POLL" \
            -e PROGRAM="$program" \
            -e AFL_DISABLE_TRIM=1 \
            "${ARGS_FLAGS[@]}" \
            "$image"

        launched=$((launched + 1))
        idx=$((idx + 1))
    done
done

echo ""
echo "=== $launched campaigns launched ==="
echo ""
echo "CPU assignments:"
idx=0
for entry in "${CAMPAIGNS[@]}"; do
    read -r target program args suffix <<< "$entry"
    for mode in instr noinstrfast; do
        cpu1=$((CPU_START + idx * 2))
        cpu2=$((cpu1 + 1))
        echo "  rr_24h_${mode}_${suffix}: CPUs ${cpu1},${cpu2}"
        idx=$((idx + 1))
    done
done
echo ""
echo "Total CPUs used: ${CPU_START}-$((CPU_START + idx * 2 - 1)) ($((idx * 2)) cores)"
echo "Monitor with: ./monitor_24h.sh"
