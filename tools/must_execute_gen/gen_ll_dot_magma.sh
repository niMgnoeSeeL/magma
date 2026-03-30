#!/bin/bash
set -e

##
# Generate LLVM IR (.ll) and Control Flow Graphs (.dot) for Magma targets.
# This script builds a target with wllvm, extracts bitcode, and generates
# the .ll and .dot files needed for must-execute analysis.
#
# Usage: ./gen_ll_dot_magma.sh <target_name>
# Example: ./gen_ll_dot_magma.sh libxml2
#
# Output: /magma/targets/<target>/data/<library>.o.ll
#         /magma/targets/<target>/data/dot/*.dot
##

TARGET_NAME="${1:?Usage: $0 <target_name> (libxml2|openssl|sqlite3)}"
export TARGET="/magma/targets/$TARGET_NAME"

if [ ! -d "$TARGET" ]; then
    echo "ERROR: Target directory $TARGET does not exist"
    exit 1
fi

# Common compiler flags for debug info + no optimization
export CC=wllvm
export CXX=wllvm++
export LLVM_COMPILER=clang
export CFLAGS="-O0 -g -gdwarf-4 -grecord-gcc-switches -fno-inline -fno-omit-frame-pointer -fno-eliminate-unused-debug-types"
export CXXFLAGS="-O0 -g -gdwarf-4 -grecord-gcc-switches -fno-inline -fno-omit-frame-pointer -fno-eliminate-unused-debug-types"

DATA_DIR="$TARGET/data"
rm -rf "$DATA_DIR"
mkdir -p "$DATA_DIR"

echo "=== Generating LLVM IR + CFGs for $TARGET_NAME ==="
echo "Target: $TARGET"
echo "Data dir: $DATA_DIR"

# -------------------------------------------------------------------
# Phase 1: Fetch source if not already present
# -------------------------------------------------------------------
if [ ! -d "$TARGET/repo" ] || [ -z "$(ls -A "$TARGET/repo" 2>/dev/null)" ]; then
    echo "Fetching source for $TARGET_NAME..."
    export OUT="/tmp/magma_out"
    mkdir -p "$OUT"
    bash "$TARGET/fetch.sh"
fi

# -------------------------------------------------------------------
# Phase 2: Build with wllvm (target-specific)
# -------------------------------------------------------------------
echo "Building $TARGET_NAME with wllvm..."

case "$TARGET_NAME" in
    libxml2)
        cd "$TARGET/repo"
        make clean 2>/dev/null || true
        make distclean 2>/dev/null || true
        ./autogen.sh \
            --disable-shared \
            --without-debug \
            --without-ftp \
            --without-http \
            --without-legacy \
            --without-python
        make -j$(nproc)

        LIBRARY="$TARGET/repo/.libs/libxml2.a"
        BASE_PATH="$TARGET/repo/"
        ;;

    openssl)
        cd "$TARGET/repo"
        make clean 2>/dev/null || true

        ./config --debug -DPEDANTIC -DFUZZING_BUILD_MODE_UNSAFE_FOR_PRODUCTION \
            no-shared no-module \
            enable-tls1_3 enable-rc5 enable-md2 enable-ec_nistp_64_gcc_128 \
            enable-ssl3 enable-ssl3-method enable-nextprotoneg \
            enable-weak-ssl-ciphers \
            $CFLAGS -fno-sanitize=alignment

        make -j$(nproc) LDCMD="$CXX $CXXFLAGS"

        # Process libssl.a and libcrypto.a separately, then merge bitcode
        # (they share some symbols, so we can't just combine the archives)
        OPENSSL_MERGE=1
        LIBRARY="$TARGET/repo/libssl.a"
        LIBRARY2="$TARGET/repo/libcrypto.a"
        BASE_PATH="$TARGET/repo/"
        ;;

    sqlite3)
        WORK="$TARGET/work"
        rm -rf "$WORK"
        mkdir -p "$WORK"
        cd "$WORK"

        export CFLAGS="$CFLAGS -DSQLITE_MAX_LENGTH=128000000 \
                       -DSQLITE_MAX_SQL_LENGTH=128000000 \
                       -DSQLITE_MAX_MEMORY=25000000 \
                       -DSQLITE_PRINTF_PRECISION_LIMIT=1048576 \
                       -DSQLITE_DEBUG=1 \
                       -DSQLITE_MAX_PAGE_COUNT=16384"

        "$TARGET/repo"/configure --disable-shared --enable-rtree
        make -j$(nproc) || true
        make sqlite3.c || true

        # sqlite3 produces a .o directly, not a .a archive
        LIBRARY="$WORK/sqlite3.o"
        # sqlite3 amalgamation builds in work/ dir, debug paths reference work/sqlite3.c
        BASE_PATH="$TARGET/"
        ;;

    *)
        echo "ERROR: Unknown target: $TARGET_NAME"
        echo "Supported targets: libxml2, openssl, sqlite3"
        exit 1
        ;;
esac

if [ ! -f "$LIBRARY" ]; then
    echo "ERROR: Library not found at $LIBRARY"
    exit 1
fi
echo "Library built: $LIBRARY ($(du -h "$LIBRARY" | cut -f1))"

# -------------------------------------------------------------------
# Phase 3: Extract bitcode and generate LLVM IR
# -------------------------------------------------------------------
echo "Extracting bitcode..."

# Helper: extract bitcode from a single archive or object file
extract_bc_from_lib() {
    local lib="$1"
    local out_bc="$2"
    local temp_dir="$3"

    mkdir -p "$temp_dir"
    pushd "$temp_dir" > /dev/null

    if [[ "$lib" == *.a ]]; then
        llvm-ar x "$lib" || { echo "Failed to extract archive $lib"; exit 1; }

        # OpenSSL 3.x bundles provider copies (liblegacy-lib-*, libdefault-lib-*,
        # libcommon-lib-*, libfips-lib-*) that duplicate core libcrypto-lib-* objects.
        # Remove them to avoid duplicate symbol errors in llvm-link.
        rm -f liblegacy-lib-*.o libdefault-lib-*.o libcommon-lib-*.o libfips-lib-*.o 2>/dev/null
        echo "  Objects after dedup: $(ls *.o 2>/dev/null | wc -l)"

        # Merge into single .o, then extract bitcode
        ld --relocatable --allow-multiple-definition *.o -o merged.o \
            || { echo "Failed to link objects from $lib"; exit 1; }
        extract-bc merged.o -o "$out_bc" \
            || { echo "Failed to extract bitcode from $lib"; exit 1; }
    else
        cp "$lib" "$(basename "$lib")"
        extract-bc "$(basename "$lib")" -o "$out_bc" \
            || { echo "Failed to extract bitcode from $lib"; exit 1; }
    fi

    popd > /dev/null
    rm -rf "$temp_dir"
}

library_ll="combined.o.ll"

if [ "${OPENSSL_MERGE:-0}" = "1" ]; then
    # OpenSSL: extract bitcode from libssl and libcrypto separately,
    # then merge with --override to handle shared symbols
    echo "Extracting bitcode from libssl.a..."
    extract_bc_from_lib "$LIBRARY" "$DATA_DIR/libssl.bc" "$DATA_DIR/temp_ssl"

    echo "Extracting bitcode from libcrypto.a..."
    extract_bc_from_lib "$LIBRARY2" "$DATA_DIR/libcrypto.bc" "$DATA_DIR/temp_crypto"

    echo "Merging bitcode (libssl + libcrypto)..."
    llvm-link --suppress-warnings \
        "$DATA_DIR/libssl.bc" \
        --override "$DATA_DIR/libcrypto.bc" \
        -o "$DATA_DIR/combined.bc" || { echo "Failed to merge bitcode"; exit 1; }

    llvm-dis "$DATA_DIR/combined.bc" -o "$DATA_DIR/$library_ll" || { echo "Failed to disassemble"; exit 1; }
    rm -f "$DATA_DIR/libssl.bc" "$DATA_DIR/libcrypto.bc" "$DATA_DIR/combined.bc"
else
    # Single library
    library_name=$(basename "$LIBRARY")
    library_obj="${library_name%.*}.o"
    library_bc="${library_obj}.bc"
    library_ll="${library_obj}.ll"
    library_temp_dir="$(dirname "$LIBRARY")/temp_bc_extract"

    extract_bc_from_lib "$LIBRARY" "$DATA_DIR/$library_bc" "$library_temp_dir"
    llvm-dis "$DATA_DIR/$library_bc" -o "$DATA_DIR/$library_ll" || { echo "Failed to disassemble"; exit 1; }
    rm -f "$DATA_DIR/$library_bc"
fi

echo "LLVM IR generated: $DATA_DIR/$library_ll ($(du -h "$DATA_DIR/$library_ll" | cut -f1))"

# -------------------------------------------------------------------
# Phase 4: Generate Control Flow Graphs
# -------------------------------------------------------------------
echo "Generating CFG .dot files..."

mkdir -p "$DATA_DIR/dot"

PARALLEL_JOBS=${PARALLEL_JOBS:-64}

if [ "${OPENSSL_MERGE:-0}" = "1" ]; then
    # Parallel dot generation: extract bitcode from individual .o files,
    # then run opt -dot-cfg on each in parallel across multiple cores.
    echo "Extracting per-TU bitcode for parallel dot generation..."
    BC_INDIV="$DATA_DIR/bc_individual"
    mkdir -p "$BC_INDIV"

    for lib in "$LIBRARY" "$LIBRARY2"; do
        lib_base=$(basename "$lib" .a)
        temp="$DATA_DIR/temp_indiv_${lib_base}"
        mkdir -p "$temp"
        pushd "$temp" > /dev/null

        llvm-ar x "$lib"
        # Remove provider duplicates (same as in extract_bc_from_lib)
        rm -f liblegacy-lib-*.o libdefault-lib-*.o libcommon-lib-*.o libfips-lib-*.o 2>/dev/null

        for obj in *.o; do
            [ -f "$obj" ] || continue
            bc_out="$BC_INDIV/${lib_base}_${obj%.o}.bc"
            extract-bc "$obj" -o "$bc_out" 2>/dev/null || true
        done

        popd > /dev/null
        rm -rf "$temp"
    done

    BC_COUNT=$(find "$BC_INDIV" -name '*.bc' | wc -l)
    echo "Extracted $BC_COUNT individual bitcode files"

    echo "Generating dot files in parallel ($PARALLEL_JOBS cores)..."
    find "$BC_INDIV" -name '*.bc' | \
        xargs -P "$PARALLEL_JOBS" -I{} sh -c \
            'cd "'"$DATA_DIR/dot"'" && opt -enable-new-pm=0 -dot-cfg "{}" -o /dev/null 2>/dev/null'

    rm -rf "$BC_INDIV"
else
    pushd "$DATA_DIR/dot" > /dev/null
    opt -enable-new-pm=0 -dot-cfg "$DATA_DIR/$library_ll" -o /dev/null 2>&1 | tail -5
    popd > /dev/null
fi

DOT_COUNT=$(find "$DATA_DIR/dot/" -type f -name '*.dot' -o -name '.*.dot' | wc -l)
echo "Generated $DOT_COUNT .dot files"

# -------------------------------------------------------------------
# Phase 5: Run must-execute analysis
# -------------------------------------------------------------------
echo "Running must-execute analysis..."

LL_FILE=$(find "$DATA_DIR" -maxdepth 1 -name '*.ll' -type f | head -1)
if [ -z "$LL_FILE" ]; then
    echo "ERROR: No .ll file found in $DATA_DIR"
    exit 1
fi

cd /must-execute
python3 must-execute-analysis.py \
    "$LL_FILE" \
    "$DATA_DIR/dot/" \
    "$DATA_DIR/must_execute-compact" \
    --base_path="$BASE_PATH" \
    --log-level INFO

# Verify output
if [ -f "$DATA_DIR/must_execute-compact.pkl" ]; then
    echo "=== SUCCESS ==="
    echo "Must-execute pickle: $DATA_DIR/must_execute-compact.pkl"
    ls -lh "$DATA_DIR/must_execute-compact.pkl"

    # Quick verification
    python3 -c "
import pickle, sys
obj = pickle.load(open('$DATA_DIR/must_execute-compact.pkl', 'rb'))
print(f'loc2bb files: {len(obj[\"loc2bb\"])}')
print(f'MEG_intra nodes: {obj[\"MEG_intra\"].number_of_nodes()}')
print(f'MEG_inter nodes: {obj[\"MEG_inter\"].number_of_nodes()}')
"
else
    echo "ERROR: must_execute-compact.pkl not generated"
    exit 1
fi

# Cleanup temporary files
rm -rf "$library_temp_dir"
echo "=== Done with $TARGET_NAME ==="
