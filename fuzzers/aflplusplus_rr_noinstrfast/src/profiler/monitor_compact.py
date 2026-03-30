from __future__ import annotations
import argparse
import logging
import os
import signal
import subprocess
import time
import pickle
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, cast
import networkx as nx

from ini import (
    load_ini_section,
    get_path,
    get_int,
    get_float,
    get_str,
    get_bool,
)
from gt_compact import GoodTuringManager
from perf import PerfConfig, PerfMonitor

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def get_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Continuous perf monitor with online Good-Turing"
    )
    ap.add_argument(
        "config",
        help="Path to config.ini (keys under [perf] or [monitor])",
    )
    ap.add_argument(
        "--output",
        required=True,
        help="Output file for residual risk CSV",
    )
    ap.add_argument(
        "--hz",
        type=int,
        required=True,
        help="Sampling frequency",
    )
    ap.add_argument(
        "--sample-interval",
        type=float,
        required=True,
        help="Interval (in seconds) between Good-Turing updates",
    )
    ap.add_argument(
        "--addr2line",
        help="Tool to use for addr2line",
        default="llvm-addr2line-14",
    )
    ap.add_argument(
        "--debug",
        action="store_true",
        help="Force debug logging",
    )
    return ap


def _sigterm_to_keyboardint(signum, frame):
    raise KeyboardInterrupt


# =========================
# Process discovery (as before)
# =========================


def find_stable_pid(
    bin_name: str,
    sleep_between_samples: float = 0.0001,
    exact: bool = False,
) -> int:
    def _pgrep(name: str, exact: bool = False) -> List[int]:
        args = ["pgrep"]
        if exact:
            args.append("-x")
        args.append(name[:15])  # Linux limits process name to 15 chars
        try:
            out = subprocess.run(
                args, check=False, capture_output=True, text=True
            )
        except FileNotFoundError:
            try:
                import psutil  # type: ignore
            except Exception as exc:
                raise RuntimeError(
                    "Neither pgrep nor psutil is available"
                ) from exc
            pids: List[int] = []
            for p in psutil.process_iter(["name"]):
                try:
                    pname = p.info.get("name") or ""
                    ok = (pname == name) if exact else (name in pname)
                    if ok:
                        pids.append(p.pid)
                except Exception:
                    continue
            return sorted(set(pids))

        if out.returncode not in (0, 1):
            raise RuntimeError(
                f"pgrep failed (rc={out.returncode}): {out.stderr.strip()}"
            )
        if not out.stdout:
            return []
        pids = []
        for line in out.stdout.splitlines():
            line = line.strip()
            if line:
                try:
                    pids.append(int(line))
                except ValueError:
                    pass
        return sorted(set(pids))

    def _intersect(a: Iterable[int], b: Iterable[int]) -> List[int]:
        return sorted(set(a).intersection(b))

    A = _pgrep(bin_name, exact=exact)
    time.sleep(sleep_between_samples)
    B = _pgrep(bin_name, exact=exact)
    C = _intersect(A, B)
    if not C:
        raise RuntimeError(
            f"No common PID in first two samples for [{bin_name}]\n  sample1: {A}\n  sample2: {B}"
        )
    time.sleep(sleep_between_samples)
    D = _pgrep(bin_name, exact=exact)
    E = _intersect(C, D)
    if not E:
        raise RuntimeError(
            f"No candidate survived sanity check for [{bin_name}]\n  sample1: {A}\n  sample2: {B}\n  sample3: {D}"
        )
    return min(E)


def main() -> None:
    ap = get_arg_parser()
    args = ap.parse_args()
    output_path = Path(args.output)
    hz = args.hz
    sample_interval = args.sample_interval
    addr2line_bin = args.addr2line

    try:
        signal.signal(signal.SIGTERM, _sigterm_to_keyboardint)
    except Exception:
        pass

    # Load configuration from INI
    ini_path = Path(args.config).absolute()
    if not ini_path.exists():
        ap.error(f"Config file not found: {ini_path}")

    sec = load_ini_section(ini_path, ap)

    # Required
    bin_path = get_path(sec, "bin_path")
    if bin_path is None:
        ap.error("Missing required key: bin_path")

    # Optional / with defaults
    src_regex = cast(str, get_str(sec, "src_regex", ap, default=".*"))
    base_path = cast(str, get_str(sec, "base_path", ap, default="/"))

    # Set up PerfConfig
    logger.info("[monitor] starting PerfMonitor...")
    pid = get_int(sec, "pid", ap, required=False)
    if pid is None:
        pid = find_stable_pid(os.path.basename(str(bin_path)), exact=True)
    cfg = PerfConfig(
        hz=hz,
        pid=pid,
        bin_path=bin_path,
        base_path=base_path,
        sample_interval=sample_interval,
        src_regex=src_regex,
        addr2line=addr2line_bin,
    )
    logger.setLevel(logging.DEBUG if args.debug else logging.INFO)
    cfg.debug = bool(args.debug)
    logger.info("[monitor] done PerfConfig setup.")

    # Load must_exec object if given
    must_exec_path = get_str(sec, "must_exec", ap, default=None)
    if must_exec_path:
        logger.info(f"[must_exec] loading from {must_exec_path}...")
        start_time = time.time()
        must_exec_obj = pickle.load(open(must_exec_path, "rb"))
        logger.info(f"[must_exec] loaded. Time={time.time() - start_time:.2f}s")
    else:
        must_exec_obj = None

    # Setting GT object with must_exec
    logger.info("[monitor] setting GoodTuringManager...")
    GT = GoodTuringManager.create()
    if must_exec_obj:
        GT.set_must_exec_obj(must_exec_obj)
    logger.info("[monitor] done GoodTuringManager setup.")

    # Start PerfMonitor
    mon = PerfMonitor(cfg)
    try:
        mon.start()
        logger.info("[monitor] PerfMonitor started.")
        start_time = time.time()
        with open(output_path, "w") as f:
            f.write("time,N,N_stacktraces,inter_psi1,inter_p0\n")
        while True:
            if mon.stop_evt.is_set():
                break
            for smp in mon:
                GT.update_from_incidence_data(smp)
                stats = GT.get_stats()
                time_elapsed = time.time() - start_time
                with open(output_path, "a") as f:
                    f.write(
                        f"{time_elapsed:.2f},{GT.N},{GT.n_stacktraces},{stats['psi1']},{stats['p0']:.6e}\n"
                    )
                logger.info(
                    f"[monitor] \
t_main={time_elapsed:.2f}s, \
t_last_mon={mon.last_sample_time:.2f}, \
size(queue)={mon.samples.qsize()}, \
N={GT.N}, N_stacktraces={GT.n_stacktraces}, \
size(des_cache)={len(GT.des_cache) if GT.des_cache else 0}, \
size(covered_cache[1+, 2+])=({len(GT.covered_cache['1+']) if GT.covered_cache else 0}, {len(GT.covered_cache['2+']) if GT.covered_cache else 0})"
                )
    except KeyboardInterrupt:
        pass
    finally:
        mon.stop()
        return


if __name__ == "__main__":
    main()
