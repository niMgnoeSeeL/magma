# Magma + Residual Risk Estimation

This is a fork of [HexHive/magma](https://github.com/HexHive/magma) (a ground-truth fuzzing benchmark; [documentation](https://hexhive.epfl.ch/magma)) extended with two AFL++ fuzzer variants for residual risk estimation experiments.

## What Was Added

Two custom AFL++ fuzzers that estimate discovery probability (residual risk) during fuzzing:

- **`aflplusplus_rr_instr`**: Coverage-instrumented AFL++ with singleton-based residual risk estimation via a custom mutator library.
- **`aflplusplus_rr_noinstrfast`**: Non-instrumented AFL++ with profiler-based residual risk estimation using hardware performance counters (`perf`) and must-execute analysis.

### Targets

| Target | Programs | Drivers |
|---|---|---|
| libxml2 | `libxml2_xml_read_memory_fuzzer`, `xmllint` | 2 |
| openssl | `asn1`, `asn1parse`, `bignum`, `client`, `server`, `x509` | 6 |
| sqlite3 | `sqlite3_fuzz` | 1 |

Each target is run in both modes, totaling 18 campaigns per repetition.

## Requirements

- Linux x86_64 with Docker
- `perf` support for noinstrfast mode (requires `SYS_ADMIN`, `SYS_PTRACE`, `PERFMON`, `IPC_LOCK` capabilities)
- 2 CPUs per container (36 CPUs total for all 18 campaigns)
- Sufficient disk and RAM for Docker images

## Quick Start

### 1. Build Docker Images

```sh
# Build INSTR mode images for all targets
bash build_rr_instr.sh

# Build NOINSTRFAST mode images for all targets
bash build_rr_noinstrfast.sh
```

This builds 6 images: `magma/aflplusplus_rr_{instr,noinstrfast}:{libxml2,openssl,sqlite3}`.

### 2. Run 24-Hour Campaigns

**Automated (multiple repetitions):**
```sh
# Run 5 repetitions, starting from rep0
bash run_24h_repeat.sh 5 0
```

This launches all 18 campaigns per repetition, waits for completion (~24h), collects results to `results/magma_24h_rep{N}/`, and cleans up containers before starting the next rep.

**Manual (single target, for testing):**
```sh
# INSTR mode, libxml2, 10 minutes
bash run_rr_instr.sh libxml2 600

# NOINSTRFAST mode, openssl, 10 minutes, pin to CPU 0
bash run_rr_noinstrfast.sh openssl 600 0
```

### 3. Results

Results are saved to `results/magma_24h_rep{N}/` with one directory per campaign:

- **INSTR mode** (`rr_24h_instr_*`):
  - `findings/default/records.csv` -- residual risk estimates (column 8 = discovery probability)
  - `findings/default/fuzzer_stats` -- AFL++ throughput statistics
  - `monitor/` -- Magma canary snapshots (bug reach/trigger timestamps)

- **NOINSTRFAST mode** (`rr_24h_noinstrfast_*`):
  - `residual_risk/rr_output.csv` -- profiler-based residual risk estimates (column 5 = inter_p0)
  - `fuzzing_output/default/fuzzer_stats` -- AFL++ throughput statistics
  - `monitor/` -- Magma canary snapshots

## Repository Structure

```
fuzzers/
  aflplusplus_rr_instr/        # INSTR fuzzer: fetch, build, instrument, run
  aflplusplus_rr_noinstrfast/  # NOINSTRFAST fuzzer + profiler (monitor_fast.py)
targets/
  libxml2/                     # libxml2 target config + must-execute data
  openssl/                     # openssl target config + fuzz drivers + must-execute data
  sqlite3/                     # sqlite3 target config + must-execute data
tools/
  must_execute_gen/            # Tool to regenerate must_execute-compact.pkl files
docker/Dockerfile              # Parameterized Dockerfile for all image builds
magma/                         # Modified Magma framework (run.sh, canary instrumentation)
build_rr_instr.sh              # Build INSTR Docker images
build_rr_noinstrfast.sh        # Build NOINSTRFAST Docker images
run_24h_repeat.sh              # Main entry point: N repetitions of 24h campaigns
launch_all_24h.sh              # Launch all 18 containers for one repetition
run_rr_instr.sh                # Manual single-target INSTR run
run_rr_noinstrfast.sh          # Manual single-target NOINSTRFAST run
```

## Must-Execute Data

The `targets/{target}/data/must_execute-compact.pkl` files contain pre-computed must-execute analysis results used by the noinstrfast profiler to amplify partial coverage observations. These can be regenerated using `tools/must_execute_gen/`.
