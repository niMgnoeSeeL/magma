#!/bin/bash

##
# Pre-requirements:
# - env TARGET: path to target work dir
##

# Try mirrors in order: www3 (SF), www2 (Newark), www (Dallas)
for host in www3.sqlite.org www2.sqlite.org www.sqlite.org; do
  if curl -f "https://$host/src/tarball/sqlite.tar.gz?r=8c432642572c8c4b" \
    -o "$OUT/sqlite.tar.gz" 2>/dev/null; then
    mkdir -p "$TARGET/repo" && \
    tar -C "$TARGET/repo" --strip-components=1 -xzf "$OUT/sqlite.tar.gz"
    exit 0
  fi
done
echo "ERROR: All sqlite.org mirrors failed"
exit 1