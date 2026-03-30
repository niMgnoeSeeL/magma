#!/bin/bash
set -e

##
# Build wrapper for AFL++ instr mode
# Uses the same pattern as noinstrfast: build library only, skip executables
##

SAVED_LIBS="$LIBS"
unset LIBS

cd "$TARGET/repo" 2>/dev/null || cd "$TARGET/work" 2>/dev/null ||  true

# Run configure without LIBS
if [ -f "autogen.sh" ]; then
    ./autogen.sh --with-http=no --with-python=no --with-lzma=yes --with-threads=no --disable-shared
elif [ -f "configure" ]; then
    ./configure --disable-shared
elif [ -f "Configure" ]; then
    # OpenSSL uses Configure (capital C) and LDLIBS instead of LIBS
    export LDLIBS="$SAVED_LIBS"
    ./config --debug enable-fuzz-libfuzzer enable-fuzz-afl disable-tests -DPEDANTIC \
        -DFUZZING_BUILD_MODE_UNSAFE_FOR_PRODUCTION no-shared no-module \
        enable-tls1_3 enable-rc5 enable-md2 enable-ec_nistp_64_gcc_128 enable-ssl3 \
        enable-ssl3-method enable-nextprotoneg enable-weak-ssl-ciphers \
        $CFLAGS -fno-sanitize=alignment
fi

# Restore LIBS for make
export LIBS="$SAVED_LIBS"

make -j$(nproc) clean || true

# Build library only (not executables like xmllint that need special linking)
if make -n libxml2.la 2>/dev/null >/dev/null; then
    # libxml2
    make -j$(nproc) libxml2.la

    # Build fuzz targets manually
    for fuzzer in libxml2_xml_read_memory_fuzzer libxml2_xml_reader_for_file_fuzzer; do
        $CXX $CXXFLAGS -std=c++11 -Iinclude/ -I"$TARGET/src/" \
            "$TARGET/src/$fuzzer.cc" -o "$OUT/$fuzzer" \
            .libs/libxml2.a $LDFLAGS $LIBS -lz -llzma
    done

elif [ -f "Makefile" ] && grep -q "build_libs" Makefile; then
    # OpenSSL
    # Build libraries first, then the full project (including fuzzers)
    make -j$(nproc) build_libs
    make -j$(nproc) LDCMD="$CXX $CXXFLAGS"

    # OpenSSL builds its own fuzzers, copy them to OUT
    fuzzers=$(find fuzz -executable -type f '!' -name \*.py '!' -name \*-test '!' -name \*.pl 2>/dev/null || true)
    for f in $fuzzers; do
        fuzzer=$(basename $f)
        cp $f "$OUT/"
    done

elif [ -d "$TARGET" ] && grep -q "sqlite" "$TARGET/build.sh" 2>/dev/null; then
    # SQLite - needs special handling with work directory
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

    # Configure from work directory
    "$TARGET/repo"/configure --disable-shared --enable-rtree
    make -j$(nproc)
    make sqlite3.c

    # Build fuzzer
    $CC $CFLAGS -I. \
        "$TARGET/repo/test/ossfuzz.c" "./sqlite3.o" \
        -o "$OUT/sqlite3_fuzz" \
        $LDFLAGS $LIBS -pthread -ldl -lm
else
    # Fallback: just run make
    make -j$(nproc)
fi
