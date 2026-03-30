#!/bin/bash
set -e

##
# Pre-requirements: Run as root
##

# Prevent interactive prompts during package installation
export DEBIAN_FRONTEND=noninteractive

# Install base dependencies
apt-get update && \
    apt-get install -y make build-essential git wget

# Install LLVM 14 (matches user's setup on Ubuntu 22.04)
apt-get install -y gnupg lsb-release software-properties-common && \
    wget https://apt.llvm.org/llvm.sh && \
    chmod +x llvm.sh && \
    ./llvm.sh 14 && \
    rm -f ./llvm.sh

# Set up LLVM 14 as default
update-alternatives --install /usr/bin/clang clang /usr/bin/clang-14 140 \
    --slave /usr/bin/clang++ clang++ /usr/bin/clang++-14 \
    --slave /usr/bin/opt opt /usr/bin/opt-14 \
    --slave /usr/bin/llvm-link llvm-link /usr/bin/llvm-link-14 \
    --slave /usr/bin/llvm-dis llvm-dis /usr/bin/llvm-dis-14 \
    --slave /usr/bin/llvm-ar llvm-ar /usr/bin/llvm-ar-14 \
    --slave /usr/bin/llvm-nm llvm-nm /usr/bin/llvm-nm-14 \
    --slave /usr/bin/llvm-as llvm-as /usr/bin/llvm-as-14 \
    --slave /usr/bin/llvm-config llvm-config /usr/bin/llvm-config-14

# Clean up
apt-get purge -y --auto-remove gnupg lsb-release software-properties-common
rm -rf /var/lib/apt/lists/*

# Install AFL++ build dependencies
apt-get update && \
    apt-get install -y \
        python3-dev automake flex bison \
        libglib2.0-dev libpixman-1-dev python3-setuptools cargo libgtk-3-dev \
        gcc-$(gcc --version|head -n1|sed 's/\..*//'|sed 's/.* //')-plugin-dev \
        libstdc++-$(gcc --version|head -n1|sed 's/\..*//'|sed 's/.* //')-dev \
        ninja-build cpio libcapstone-dev

# Install perf and Python dependencies for noinstrfast mode
# These are needed for perf profiler and monitor_fast.py
apt-get install -y \
    linux-tools-generic linux-tools-$(uname -r) \
    python3-pip python3-numpy

# Install Python packages needed by monitor_fast.py
pip3 install --no-cache-dir posix_ipc networkx

# Clean up
rm -rf /var/lib/apt/lists/*
