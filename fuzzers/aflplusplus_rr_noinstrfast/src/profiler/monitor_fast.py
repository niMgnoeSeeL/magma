from __future__ import annotations
import argparse
import logging
import os
import signal
import subprocess
import time
import pickle
import threading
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
from gt_compact_fast import GoodTuringManager
from perf_fast import PerfConfig, PerfMonitor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s:%(name)s:%(message)s",
    force=True,
)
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
        help="Sampling frequency (absolute)",
    )
    ap.add_argument(
        "--hz-ratio",
        type=float,
        help="Target ratio: profiler hz / execs_ps_last_min",
    )
    ap.add_argument(
        "--period",
        type=int,
        help="Sampling period (event count)",
    )
    ap.add_argument(
        "--period-ratio",
        type=float,
        help="Target ratio: samples_per_sec / execs_ps_last_min (period mode)",
    )
    ap.add_argument(
        "--period-event",
        default="instructions:u",
        help="Perf event for period mode (default: instructions:u)",
    )
    ap.add_argument(
        "--period-warmup",
        type=float,
        default=60.0,
        help="Seconds to measure event rate for initial period (default: 60)",
    )
    ap.add_argument(
        "--sample-interval",
        type=float,
        required=True,
        help="Interval (in seconds) between Good-Turing updates",
    )
    ap.add_argument(
        "--fuzzer-stats",
        help="Path to fuzzer_stats (required for --hz-ratio/--period-ratio)",
    )
    ap.add_argument(
        "--ratio-check",
        type=int,
        default=60,
        help="Seconds between ratio checks (default: 60)",
    )
    ap.add_argument(
        "--ratio-tolerance",
        type=float,
        default=0.1,
        help="Allowed relative deviation from target ratio (default: 0.1)",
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
    try:
        os.write(2, b"[monitor] received SIGTERM; shutting down\n")
    except Exception:
        pass
    raise KeyboardInterrupt


# =========================
# fuzzer_stats helpers
# =========================


def _read_fuzzer_stats(path: Path) -> Dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return {}
    stats: Dict[str, str] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        stats[key.strip()] = val.strip()
    return stats


def _get_int(stats: Dict[str, str], key: str) -> Optional[int]:
    val = stats.get(key)
    if not val:
        return None
    try:
        return int(float(val))
    except ValueError:
        return None


def _get_float(stats: Dict[str, str], key: str) -> Optional[float]:
    val = stats.get(key)
    if not val:
        return None
    try:
        return float(val)
    except ValueError:
        return None


def _wait_for_execs_ps_last_min(
    path: Path, *, min_age_s: int = 60, poll_s: float = 1.0
) -> float:
    spinner = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    spin_idx = 0
    start = time.time()
    spin_s = 0.1
    next_poll = start
    next_spin = start
    execs_ps: Optional[float] = None
    waiting_stable = False
    while True:
        now = time.time()
        if now >= next_poll:
            stats = _read_fuzzer_stats(path)
            execs_ps = _get_float(stats, "execs_ps_last_min")
            waiting_stable = False
            if execs_ps and execs_ps > 0:
                start_time = _get_int(stats, "start_time")
                last_update = _get_int(stats, "last_update")
                if (
                    start_time is not None
                    and last_update is not None
                    and last_update - start_time < min_age_s
                ):
                    waiting_stable = True
                else:
                    try:
                        os.write(2, b"\r" + b" " * 80 + b"\r")
                    except Exception:
                        pass
                    return execs_ps
            next_poll = now + poll_s

        if now >= next_spin:
            elapsed = int(now - start)
            if waiting_stable:
                msg = (
                    f"\r[monitor] waiting for stable execs_ps_last_min... "
                    f"{spinner[spin_idx % len(spinner)]} elapsed={elapsed}s"
                )
            else:
                msg = (
                    f"\r[monitor] waiting for execs_ps_last_min... "
                    f"{spinner[spin_idx % len(spinner)]} elapsed={elapsed}s"
                )
            try:
                os.write(2, msg.encode("utf-8"))
            except Exception:
                pass
            spin_idx += 1
            next_spin = now + spin_s

        sleep_for = min(next_poll, next_spin) - time.time()
        if sleep_for > 0:
            time.sleep(sleep_for)


def _calc_hz_from_ratio(ratio: float, execs_ps: float) -> int:
    return max(1, int(round(ratio * execs_ps)))


def _ratio_deviation(
    target_ratio: float, execs_ps: float, current_hz: float
) -> Optional[float]:
    if execs_ps <= 0 or target_ratio <= 0:
        return None
    current_ratio = current_hz / execs_ps
    return abs(current_ratio - target_ratio) / target_ratio


def _read_proc_cpu_ticks(pid: int) -> Optional[int]:
    stat_path = Path(f"/proc/{pid}/stat")
    try:
        text = stat_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    rparen = text.rfind(")")
    if rparen == -1:
        return None
    fields = text[rparen + 2 :].split()
    if len(fields) < 13:
        return None
    try:
        utime = int(fields[11])
        stime = int(fields[12])
    except ValueError:
        return None
    return utime + stime


def _read_sysctl_int(path: str) -> Optional[int]:
    try:
        return int(Path(path).read_text(encoding="utf-8").strip())
    except Exception:
        return None


def _measure_event_rate(
    pid: int, event: str, duration_s: float
) -> Optional[float]:
    if duration_s <= 0:
        return None
    cmd = [
        "perf",
        "stat",
        "-e",
        event,
        "-p",
        str(pid),
        "--",
        "sleep",
        f"{duration_s:.2f}",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return None
    text = proc.stderr or ""
    for line in text.splitlines():
        if event not in line:
            continue
        parts = line.strip().split()
        if not parts:
            continue
        num = parts[0].replace(",", "")
        try:
            val = float(num)
        except ValueError:
            continue
        unit = parts[1] if len(parts) > 1 else ""
        if unit in ("msec", "ms"):
            val = val / 1000.0
        elif unit in ("sec", "s"):
            pass
        if event == "cpu-clock":
            val = val * 1_000_000_000.0
        if duration_s > 0:
            return val / duration_s
    return None


def _pick_period_event(
    pid: int, preferred: str, warmup_s: float
) -> Tuple[Optional[str], Optional[float]]:
    candidates = []
    for ev in [preferred, "cycles", "cpu-clock"]:
        if ev and ev not in candidates:
            candidates.append(ev)
    for ev in candidates:
        rate = _measure_event_rate(pid, ev, warmup_s)
        if rate and rate > 0:
            return ev, rate
    return None, None


# =========================
# Process discovery (as before)
# =========================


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


def find_stable_pid(
    bin_name: str,
    sleep_between_samples: float = 0.0001,
    exact: bool = False,
) -> int:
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
    # When multiple PIDs match (e.g. forkserver + worker in AFL++),
    # pick the one with highest CPU usage (the worker doing actual parsing)
    if len(E) > 1:
        best_pid = E[0]
        best_cpu = -1
        for pid in E:
            cpu = _read_proc_cpu_ticks(pid)
            if cpu is not None and cpu > best_cpu:
                best_cpu = cpu
                best_pid = pid
        return best_pid
    return E[0]


def _read_proc_starttime(pid: int) -> Optional[int]:
    """Read process start time (in clock ticks since boot) from /proc/[pid]/stat."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    rparen = text.rfind(")")
    if rparen == -1:
        return None
    fields = text[rparen + 2:].split()
    if len(fields) < 20:
        return None
    try:
        return int(fields[19])  # field 22 (0-indexed from after comm): starttime
    except (ValueError, IndexError):
        return None


def _find_worker_pid(bin_name: str, current_pid: int) -> Optional[int]:
    """Find the current worker PID for a binary.

    When AFL++ kills/respawns workers (e.g. due to timeouts), the worker PID
    changes. This function finds the newest PID matching the binary (excluding
    current_pid). Returns None if no suitable replacement is found yet
    (e.g. AFL++ hasn't spawned the new worker yet — caller should retry).
    """
    try:
        pids = _pgrep(bin_name, exact=True)
    except Exception:
        return None
    if not pids:
        return None
    # Exclude the dead PID
    candidates = [p for p in pids if p != current_pid]
    if not candidates:
        return None
    if len(candidates) == 1:
        # Only one process left — likely the forkserver. The new worker
        # hasn't been spawned yet, so return None and let the caller retry.
        return None
    # Multiple candidates: pick the newest one (most recently started).
    # The newest process is the worker; the older one is the forkserver.
    best_pid = candidates[0]
    best_start = -1
    for p in candidates:
        st = _read_proc_starttime(p)
        if st is not None and st > best_start:
            best_start = st
            best_pid = p
    return best_pid


def _wait_for_pid(
    bin_name: str, *, exact: bool = True, poll_s: float = 1.0
) -> int:
    logger.info("[monitor] waiting for pid: bin=%s exact=%s", bin_name, exact)
    while True:
        try:
            pid = find_stable_pid(bin_name, exact=exact)
            logger.info("[monitor] found pid=%d for bin=%s", pid, bin_name)
            return pid
        except RuntimeError:
            time.sleep(poll_s)


def main() -> None:
    ap = get_arg_parser()
    args = ap.parse_args()
    output_path = Path(args.output)
    sample_interval = args.sample_interval
    addr2line_bin = args.addr2line
    hz = args.hz
    hz_ratio = args.hz_ratio
    period = args.period
    period_ratio = args.period_ratio
    period_event = args.period_event
    period_warmup = args.period_warmup
    ratio_target = hz_ratio if hz_ratio is not None else period_ratio
    ratio_check = args.ratio_check
    ratio_tolerance = args.ratio_tolerance
    fuzzer_stats_path = Path(args.fuzzer_stats) if args.fuzzer_stats else None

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
    bin_path = get_path(sec, "bin_path", ini_path)
    if bin_path is None:
        ap.error("Missing required key: bin_path")

    # Optional / with defaults
    src_regex = cast(str, get_str(sec, "src_regex", ap, default=".*"))
    base_path = str(get_path(sec, "base_path", ini_path, default="/"))

    # Find PID early if period ratio mode wants warmup
    pid = get_int(sec, "pid", ap, required=False)
    warmup_thread = None
    warmup_result: Dict[str, Any] = {}

    freq_specified = hz is not None or hz_ratio is not None
    period_specified = period is not None or period_ratio is not None
    if freq_specified and period_specified:
        ap.error(
            "Specify only one of freq mode (--hz/--hz-ratio) or period mode (--period/--period-ratio)"
        )
    if not freq_specified and not period_specified:
        ap.error("Specify one of --hz/--hz-ratio or --period/--period-ratio")
    if freq_specified and (hz is None) == (hz_ratio is None):
        ap.error("Specify exactly one of --hz or --hz-ratio")
    if period_specified and (period is None) == (period_ratio is None):
        ap.error("Specify exactly one of --period or --period-ratio")

    if period_ratio is not None:
        warmup_result = {
            "pid": pid,
            "event": None,
            "rate": None,
            "error": None,
        }
        logger.info(
            "[monitor] period ratio: starting warmup in parallel with execs_ps wait"
        )

        def _warmup_worker() -> None:
            try:
                pid_local = warmup_result.get("pid")
                if pid_local is None:
                    pid_local = _wait_for_pid(
                        os.path.basename(str(bin_path)), exact=True
                    )
                    warmup_result["pid"] = pid_local
                picked_event, event_rate = _pick_period_event(
                    pid_local, period_event, period_warmup
                )
                warmup_result["event"] = picked_event
                warmup_result["rate"] = event_rate
            except Exception as exc:
                warmup_result["error"] = exc

        warmup_thread = threading.Thread(
            target=_warmup_worker, name="period_warmup"
        )
        warmup_thread.daemon = True
        warmup_thread.start()

    execs_ps_ratio: Optional[float] = None
    if hz_ratio is not None or period_ratio is not None:
        if fuzzer_stats_path is None:
            fuzzer_stats_path = output_path.parent / "default" / "fuzzer_stats"
        if not fuzzer_stats_path:
            ap.error("Missing --fuzzer-stats for ratio mode")
        execs_ps = _wait_for_execs_ps_last_min(fuzzer_stats_path)
        execs_ps_ratio = execs_ps
        if hz_ratio is not None:
            hz = _calc_hz_from_ratio(hz_ratio, execs_ps)
            logger.info(
                "[monitor] ratio mode: execs_ps_last_min=%.2f, hz=%d",
                execs_ps,
                hz,
            )

    if warmup_thread is not None:
        warmup_thread.join()
        logger.info(
            "[monitor] period warmup complete: event=%s rate=%s error=%s",
            warmup_result.get("event"),
            warmup_result.get("rate"),
            warmup_result.get("error"),
        )
        if warmup_result.get("error") is not None:
            logger.info(
                "[monitor] period warmup failed: %s", warmup_result["error"]
            )

    # Set up PerfConfig
    logger.info("[monitor] starting PerfMonitor...")
    if period_ratio is not None:
        warmup_pid = warmup_result.get("pid")
        if warmup_pid is not None:
            pid = warmup_pid
    if pid is None:
        pid = _wait_for_pid(os.path.basename(str(bin_path)), exact=True)
    if period_ratio is not None:
        if execs_ps_ratio is None:
            ap.error("Missing execs_ps_last_min for period ratio mode")
        logger.info(
            "[monitor] period warmup: event=%s warmup_s=%.2f execs_ps_last_min=%.2f",
            period_event,
            period_warmup,
            execs_ps_ratio,
        )
        picked_event = warmup_result.get("event")
        event_rate = warmup_result.get("rate")
        if picked_event and event_rate and event_rate > 0:
            if picked_event != period_event:
                logger.info(
                    "[monitor] period warmup: fallback event=%s (preferred=%s)",
                    picked_event,
                    period_event,
                )
            period_event = picked_event
            insn_per_exec = event_rate / execs_ps_ratio
            period = max(1, int(round(insn_per_exec / period_ratio)))
            logger.info(
                "[monitor] period ratio mode: execs_ps_last_min=%.2f, event_rate=%.2f/s, event=%s, period=%d",
                execs_ps_ratio,
                event_rate,
                period_event,
                period,
            )
        else:
            if period_event != "cpu-clock":
                logger.info(
                    "[monitor] period warmup: forcing event=cpu-clock (preferred=%s)",
                    period_event,
                )
                period_event = "cpu-clock"
            period = 1_000_000
            logger.info(
                "[monitor] period ratio mode: execs_ps_last_min=%.2f, event_rate=n/a, period=%d (fallback)",
                execs_ps_ratio,
                period,
            )
    logger.info(
        "[monitor] perf config: mode=%s hz=%s period=%s event=%s",
        "period" if period is not None else "freq",
        str(hz) if hz is not None else "n/a",
        str(period) if period is not None else "n/a",
        period_event,
    )
    cfg = PerfConfig(
        hz=hz or 1,
        pid=pid,
        bin_path=bin_path,
        base_path=base_path,
        sample_interval=sample_interval,
        src_regex=src_regex,
        addr2line=addr2line_bin,
        sample_mode="period" if period is not None else "freq",
        period=period,
        event=period_event,
    )
    logger.setLevel(logging.DEBUG if args.debug else logging.INFO)
    cfg.debug = bool(args.debug)
    logger.info("[monitor] done PerfConfig setup.")

    # Load must_exec object if given
    must_exec_path = get_path(sec, "must_exec", ini_path, default=None)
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

    def _on_pid_dead(dead_pid: int) -> Optional[int]:
        """Called when monitored PID dies. Returns new worker PID or None."""
        nonlocal pid
        new = _find_worker_pid(os.path.basename(str(bin_path)), dead_pid)
        if new is not None:
            logger.info(
                "[monitor] worker PID %d died; reattaching to PID %d",
                dead_pid,
                new,
            )
            pid = new
        return new

    mon._on_pid_dead = _on_pid_dead
    try:
        mon.start()
        perf_cpu_pct = _read_sysctl_int(
            "/proc/sys/kernel/perf_cpu_time_max_percent"
        )
        perf_max_rate = _read_sysctl_int(
            "/proc/sys/kernel/perf_event_max_sample_rate"
        )
        logger.info(
            "[monitor] perf limits: perf_cpu_time_max_percent=%s, perf_event_max_sample_rate=%s",
            str(perf_cpu_pct) if perf_cpu_pct is not None else "n/a",
            str(perf_max_rate) if perf_max_rate is not None else "n/a",
        )
        logger.info("[monitor] PerfMonitor started.")
        start_time = time.time()
        last_ratio_check = start_time
        last_ratio_stacktraces = GT.n_stacktraces
        current_hz = hz
        current_period = period
        ticks_per_sec = os.sysconf("SC_CLK_TCK")
        last_cpu_ticks = _read_proc_cpu_ticks(pid)
        last_cpu_time = time.time()
        last_ratio_raw_samples = mon.raw_samples_total
        last_perf_max_rate = perf_max_rate
        last_pid_check = time.time()
        pid_check_interval = 5.0  # check PID liveness every 5 seconds
        bin_basename = os.path.basename(str(bin_path))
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
                now = time.time()
                if (
                    ratio_target is not None
                    and fuzzer_stats_path is not None
                    and now - last_ratio_check >= ratio_check
                ):
                    dt_ratio = now - last_ratio_check
                    delta_stacktraces = (
                        GT.n_stacktraces - last_ratio_stacktraces
                    )
                    actual_hz = (
                        delta_stacktraces / dt_ratio
                        if dt_ratio > 0 and delta_stacktraces > 0
                        else None
                    )
                    execs_ps = _get_float(
                        _read_fuzzer_stats(fuzzer_stats_path),
                        "execs_ps_last_min",
                    )
                    if execs_ps and execs_ps > 0:
                        cpu_util = None
                        perf_max_rate = _read_sysctl_int(
                            "/proc/sys/kernel/perf_event_max_sample_rate"
                        )
                        if perf_max_rate != last_perf_max_rate:
                            logger.warning(
                                "[monitor] perf_event_max_sample_rate changed: %s -> %s",
                                (
                                    str(last_perf_max_rate)
                                    if last_perf_max_rate is not None
                                    else "n/a"
                                ),
                                (
                                    str(perf_max_rate)
                                    if perf_max_rate is not None
                                    else "n/a"
                                ),
                            )
                            last_perf_max_rate = perf_max_rate
                        cpu_ticks = _read_proc_cpu_ticks(pid)
                        now_cpu = time.time()
                        if (
                            cpu_ticks is not None
                            and last_cpu_ticks is not None
                            and now_cpu > last_cpu_time
                        ):
                            cpu_dt = (cpu_ticks - last_cpu_ticks) / float(
                                ticks_per_sec
                            )
                            wall_dt = now_cpu - last_cpu_time
                            if cpu_dt >= 0 and wall_dt > 0:
                                cpu_util = cpu_dt / wall_dt
                        last_cpu_ticks = cpu_ticks
                        last_cpu_time = now_cpu

                        hz_for_ratio = (
                            actual_hz
                            if actual_hz is not None
                            else (float(current_hz) if current_hz else 0.0)
                        )
                        deviation = (
                            _ratio_deviation(
                                ratio_target, execs_ps, hz_for_ratio
                            )
                            if ratio_target is not None
                            else None
                        )
                        raw_hz = None
                        delta_raw = (
                            mon.raw_samples_total - last_ratio_raw_samples
                        )
                        if dt_ratio > 0 and delta_raw >= 0:
                            raw_hz = delta_raw / dt_ratio
                        on_cpu_hz = None
                        if cpu_util is not None and cpu_util > 0:
                            on_cpu_hz = (
                                actual_hz / cpu_util
                                if actual_hz is not None
                                else None
                            )
                        if (
                            perf_max_rate is not None
                            and raw_hz is not None
                            and raw_hz >= perf_max_rate * 0.9
                        ):
                            logger.warning(
                                "[monitor] raw_hz near perf_event_max_sample_rate: raw_hz=%.2f max_rate=%d",
                                raw_hz,
                                perf_max_rate,
                            )
                        if deviation is not None:
                            logger.info(
                                "[monitor] ratio check: execs_ps_last_min=%.2f, actual_hz=%s, raw_hz=%s, on_cpu_hz=%s, target_ratio=%.6f, deviation=%.2f%%, cpu_util=%s, current_period=%s, perf_event_max_sample_rate=%s",
                                execs_ps,
                                (
                                    f"{actual_hz:.2f}"
                                    if actual_hz is not None
                                    else "n/a"
                                ),
                                (
                                    f"{raw_hz:.2f}"
                                    if raw_hz is not None
                                    else "n/a"
                                ),
                                (
                                    f"{on_cpu_hz:.2f}"
                                    if on_cpu_hz is not None
                                    else "n/a"
                                ),
                                (
                                    ratio_target
                                    if ratio_target is not None
                                    else 0.0
                                ),
                                deviation * 100.0,
                                (
                                    f"{cpu_util:.3f}"
                                    if cpu_util is not None
                                    else "n/a"
                                ),
                                (
                                    str(current_period)
                                    if current_period is not None
                                    else "n/a"
                                ),
                                (
                                    str(perf_max_rate)
                                    if perf_max_rate is not None
                                    else "n/a"
                                ),
                            )
                        if (
                            deviation is not None
                            and deviation > ratio_tolerance
                        ):
                            if period_ratio is None:
                                desired_hz = _calc_hz_from_ratio(
                                    hz_ratio, execs_ps
                                )
                                if cpu_util is not None and cpu_util > 0:
                                    util_for_hz = max(cpu_util, 0.05)
                                    new_hz = max(
                                        1,
                                        int(round(desired_hz / util_for_hz)),
                                    )
                                else:
                                    new_hz = desired_hz
                                logger.info(
                                    "[monitor] freq target: desired_hz=%d cpu_util=%s",
                                    desired_hz,
                                    (
                                        f"{cpu_util:.3f}"
                                        if cpu_util is not None
                                        else "n/a"
                                    ),
                                )
                                if new_hz != current_hz:
                                    logger.info(
                                        "[monitor] ratio drift (%.2f%%) detected; restarting perf with hz=%d",
                                        deviation * 100.0,
                                        new_hz,
                                    )
                                    mon.restart(new_hz)
                                    current_hz = new_hz
                            else:
                                if actual_hz and current_period:
                                    desired_samples_ps = ratio_target * execs_ps
                                    # Gradual adjustment: clamp to max 2x change per check
                                    # to prevent death spiral from drastic period reduction
                                    adjustment_factor = actual_hz / desired_samples_ps
                                    adjustment_factor = max(0.5, min(2.0, adjustment_factor))
                                    new_period = max(
                                        1,
                                        int(
                                            round(
                                                current_period * adjustment_factor
                                            )
                                        ),
                                    )
                                    logger.info(
                                        "[monitor] period compute: new_period=round(current_period * clamp(actual_hz / desired_samples_ps, 0.5, 2.0)) where current_period=%d actual_hz=%.2f desired_samples_ps=%.2f adjustment_factor=%.4f",
                                        current_period,
                                        actual_hz,
                                        desired_samples_ps,
                                        adjustment_factor,
                                    )
                                    logger.info(
                                        "[monitor] period target: desired_samples_ps=%.2f current_period=%d new_period=%d",
                                        desired_samples_ps,
                                        current_period,
                                        new_period,
                                    )
                                    if new_period != current_period:
                                        logger.info(
                                            "[monitor] ratio drift (%.2f%%) detected; restarting perf with period=%d",
                                            deviation * 100.0,
                                            new_period,
                                        )
                                        mon.restart_period(
                                            new_period, period_event
                                        )
                                        current_period = new_period
                    last_ratio_stacktraces = GT.n_stacktraces
                    last_ratio_raw_samples = mon.raw_samples_total
                    last_ratio_check = now
                # Check if the monitored PID is still alive; if not, find
                # the new worker and restart perf on it.
                now_pid_check = time.time()
                if now_pid_check - last_pid_check >= pid_check_interval:
                    last_pid_check = now_pid_check
                    if not os.path.isdir(f"/proc/{pid}"):
                        new_pid = _find_worker_pid(bin_basename, pid)
                        if new_pid is not None:
                            logger.info(
                                "[monitor] worker PID %d died; reattaching to PID %d",
                                pid,
                                new_pid,
                            )
                            pid = new_pid
                            mon.restart_pid(new_pid)
                            last_cpu_ticks = _read_proc_cpu_ticks(pid)
                            last_cpu_time = time.time()
                        else:
                            logger.warning(
                                "[monitor] worker PID %d died; no replacement found yet",
                                pid,
                            )
                last_mon = mon.last_sample_time
                last_mon_str = (
                    f"{last_mon:.2f}" if last_mon is not None else "n/a"
                )
                logger.info(
                    f"[monitor] \
t_main={time_elapsed:.2f}s, \
t_last_mon={last_mon_str}, \
size(queue)={mon.samples.qsize()}, \
N={GT.N}, N_stacktraces={GT.n_stacktraces}, \
size(des_cache)={len(GT.des_cache) if GT.des_cache else 0}, \
size(covered_cache[1+, 2+])=({len(GT.covered_cache['1+']) if GT.covered_cache else 0}, {len(GT.covered_cache['2+']) if GT.covered_cache else 0})"
                )
    except KeyboardInterrupt:
        pass
    finally:
        mon.stop(kill_target=False)
        return


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
