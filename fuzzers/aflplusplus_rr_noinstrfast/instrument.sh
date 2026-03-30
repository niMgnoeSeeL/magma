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

# This fuzzer uses MIXED INSTRUMENTATION:
# - Library: compiled with vanilla clang (NO AFL++ instrumentation)
# - Fuzz driver: compiled with AFL++ compiler (WITH instrumentation)
# This allows perf profiler to sample coverage from the library

echo "=== Building with mixed instrumentation ==="
echo "Library: vanilla clang (no instrumentation)"
echo "Driver: AFL++ (with instrumentation)"

# Step 1: Build library with vanilla clang (no instrumentation)
echo "=== Step 1: Building library with vanilla clang ==="
(
    export CC="clang"
    export CXX="clang++"
    # Match low-fidelity build flags: -no-pie for absolute addresses (addr2line),
    # -fno-inline for accurate source mapping, -fno-omit-frame-pointer for perf
    export CFLAGS="$CFLAGS -no-pie -fno-pie -fno-inline -fno-omit-frame-pointer"
    export CXXFLAGS="$CXXFLAGS -no-pie -fno-pie -fno-inline -fno-omit-frame-pointer"

    # Unset LIBS during configure to avoid issues
    ORIGINAL_LIBS="$LIBS"
    unset LIBS

    # Detect target and build appropriately
    if [ -f "$TARGET/repo/autogen.sh" ]; then
        # libxml2
        echo "Detected libxml2 target"
        cd "$TARGET/repo"

        ./autogen.sh --with-http=no --with-python=no --with-lzma=yes --with-threads=no --disable-shared

        export LIBS="$ORIGINAL_LIBS"
        make -j$(nproc) clean || true
        make -j$(nproc) libxml2.la

        cp .libs/libxml2.a "$OUT/libxml2_noinstr.a"
        echo "Library built with vanilla clang: $OUT/libxml2_noinstr.a"

    elif [ -f "$TARGET/repo/Configure" ]; then
        # OpenSSL (capital C Configure)
        echo "Detected OpenSSL target"
        cd "$TARGET/repo"

        # OpenSSL's ./config treats -no-pie as an OpenSSL option, not a compiler flag.
        # Strip -no-pie/-fno-pie from CFLAGS for ./config, then pass them via CNF_CFLAGS.
        CONFIG_CFLAGS=$(echo "$CFLAGS" | sed 's/-no-pie//g; s/-fno-pie//g')

        export LDLIBS="$ORIGINAL_LIBS"
        ./config --debug enable-fuzz-libfuzzer enable-fuzz-afl disable-tests -DPEDANTIC \
            -DFUZZING_BUILD_MODE_UNSAFE_FOR_PRODUCTION no-shared no-module \
            enable-tls1_3 enable-rc5 enable-md2 enable-ec_nistp_64_gcc_128 enable-ssl3 \
            enable-ssl3-method enable-nextprotoneg enable-weak-ssl-ciphers \
            $CONFIG_CFLAGS -fno-sanitize=alignment

        export LIBS="$ORIGINAL_LIBS"
        make -j$(nproc) clean || true
        make -j$(nproc) CNF_CFLAGS="-no-pie -fno-pie" CNF_LDFLAGS="-no-pie" build_libs

        cp libssl.a "$OUT/libssl_noinstr.a"
        cp libcrypto.a "$OUT/libcrypto_noinstr.a"
        echo "Libraries built with vanilla clang: $OUT/libssl_noinstr.a, $OUT/libcrypto_noinstr.a"

    elif grep -q "sqlite" "$TARGET/build.sh" 2>/dev/null; then
        # SQLite3
        echo "Detected SQLite3 target"

        export WORK="$TARGET/work"
        rm -rf "$WORK"
        mkdir -p "$WORK"
        cd "$WORK"

        # Add SQLite-specific CFLAGS
        export CFLAGS="$CFLAGS -DSQLITE_MAX_LENGTH=128000000 \
                       -DSQLITE_MAX_SQL_LENGTH=128000000 \
                       -DSQLITE_MAX_MEMORY=25000000 \
                       -DSQLITE_PRINTF_PRECISION_LIMIT=1048576 \
                       -DSQLITE_DEBUG=1 \
                       -DSQLITE_MAX_PAGE_COUNT=16384"

        "$TARGET/repo"/configure --disable-shared --enable-rtree

        # Build sqlite3.c source file
        make sqlite3.c

        # Compile sqlite3.c to sqlite3.o with vanilla clang (no linking)
        $CC $CFLAGS -c sqlite3.c -o sqlite3.o

        cp sqlite3.o "$OUT/sqlite3_noinstr.o"
        echo "Library built with vanilla clang: $OUT/sqlite3_noinstr.o"
    else
        echo "ERROR: Unknown target"
        exit 1
    fi
)

# Step 2: Build Magma canaries with AFL++ compiler
echo "=== Step 2: Building Magma canaries with AFL++ ==="
(
    export CC="$FUZZER/repo/afl-clang-fast"
    export CXX="$FUZZER/repo/afl-clang-fast++"

    "$MAGMA/build.sh"
    echo "Magma canaries built with AFL++"
)

# Step 3: Build fuzz drivers with AFL++ and link against uninstrumented library
echo "=== Step 3: Building fuzz drivers with AFL++ ==="
(
    export CC="$FUZZER/repo/afl-clang-fast"
    export CXX="$FUZZER/repo/afl-clang-fast++"
    export CFLAGS="$CFLAGS -no-pie -fno-pie"
    export CXXFLAGS="$CXXFLAGS -no-pie -fno-pie"
    export LDFLAGS="$LDFLAGS -no-pie"

    # Add AFL++ driver library to LIBS
    export LIBS="$LIBS -l:libAFLDriver.a -lstdc++"

    # Build fuzzers (target-specific)
    if [ -f "$OUT/libxml2_noinstr.a" ]; then
        # libxml2
        echo "Building libxml2 fuzzers with AFL++ compiler..."

        for fuzzer in libxml2_xml_read_memory_fuzzer libxml2_xml_reader_for_file_fuzzer; do
            echo "Building $fuzzer..."

            $CXX $CXXFLAGS -std=c++11 -I"$TARGET/repo/include" -I"$TARGET/src/" \
                "$TARGET/src/$fuzzer.cc" -o "$OUT/$fuzzer" \
                "$OUT/libxml2_noinstr.a" $LDFLAGS $LIBS -lz -llzma

            echo "Built $fuzzer successfully"
        done

        # Build xmllint (standalone binary, no AFL driver needed)
        if [ -f "$TARGET/repo/xmllint.c" ]; then
            echo "Building xmllint..."
            $CC $CFLAGS -I"$TARGET/repo/include" \
                "$TARGET/repo/xmllint.c" -o "$OUT/xmllint" \
                "$OUT/libxml2_noinstr.a" $LDFLAGS -l:magma.o -lrt -lz -llzma -lm -lpthread
            echo "Built xmllint successfully"
        fi

    elif [ -f "$OUT/libssl_noinstr.a" ]; then
        # OpenSSL - manually compile fuzzer sources with AFL++
        echo "Building OpenSSL fuzzers with AFL++ compiler..."

        cd "$TARGET/repo"

        # Compile fuzz_rand.c once (used by all fuzzers)
        if [ -f "fuzz/fuzz_rand.c" ]; then
            $CC $CFLAGS -Iinclude -Ifuzz -c fuzz/fuzz_rand.c -o "$OUT/fuzz_rand.o"
        fi

        # Find all fuzzer source files
        for fuzzer_src in fuzz/*.c; do
            [ -e "$fuzzer_src" ] || continue

            fuzzer_name=$(basename "$fuzzer_src" .c)
            # Skip test utilities and helper files
            if [[ "$fuzzer_name" == *-test ]] || \
               [[ "$fuzzer_name" == "fuzz_rand" ]] || \
               [[ "$fuzzer_name" == "driver" ]] || \
               [[ "$fuzzer_name" == "test-"* ]]; then
                continue
            fi

            echo "Building $fuzzer_name..."

            # Compile the fuzzer and driver together (driver.c provides LLVMFuzzerTestOneInput wrapper)
            $CC $CFLAGS -Iinclude -Ifuzz \
                "$fuzzer_src" \
                fuzz/driver.c \
                "$OUT/fuzz_rand.o" \
                "$OUT/libssl_noinstr.a" "$OUT/libcrypto_noinstr.a" \
                $LDFLAGS $LIBS -ldl -pthread \
                -o "$OUT/$fuzzer_name"

            echo "Built $fuzzer_name successfully"
        done

    elif [ -f "$OUT/sqlite3_noinstr.o" ]; then
        # SQLite
        echo "Building sqlite3_fuzz with AFL++ compiler..."

        $CC $CFLAGS -I"$TARGET/work" \
            "$TARGET/repo/test/ossfuzz.c" "$OUT/sqlite3_noinstr.o" \
            -o "$OUT/sqlite3_fuzz" \
            $LDFLAGS $LIBS -pthread -ldl -lm

        echo "Built sqlite3_fuzz successfully"
    else
        echo "ERROR: No uninstrumented library found"
        exit 1
    fi
)

echo "=== Mixed instrumentation build complete ==="
echo "Library: uninstrumented (for perf sampling)"
echo "Driver: instrumented (for AFL++ feedback)"
