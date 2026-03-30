import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional, Dict, Sequence, Tuple, List, Any, Set
import subprocess
import threading
import time
import signal
import shlex
import logging
import re
import queue
import fcntl, termios

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("__main__")


STACK_IP_RE = re.compile(r"^\s*((?:0x)?[0-9a-fA-F]{4,})\b")
FRAME_BIN_RE = re.compile(r"\(([^)]+)\)\s*$")
DISCRIM_RE = re.compile(r"\s*\(discriminator:?.*\)")
TS_RE = re.compile(r"^perf\.data\.(\d{14})(\d*)$")

_START_GRACE_S = 0.2
_WAIT_TIMEOUT_S = 3.0


def pipe_bytes_available(fileobj) -> int:
    """Return number of bytes available to read from a pipe/file object."""
    fd = fileobj.fileno()
    buf = bytearray(8)
    # FIONREAD returns number of bytes available to read
    fcntl.ioctl(fd, termios.FIONREAD, buf)
    return int.from_bytes(buf[:4], byteorder=os.sys.byteorder, signed=False)


def pipe_capacity(fileobj) -> int:
    F_GETPIPE_SZ = 1032  # from linux/fcntl.h
    return fcntl.fcntl(fileobj.fileno(), F_GETPIPE_SZ)


@dataclass
class PerfConfig:
    """
    Configuration for perf monitoring and profiling.
    """

    #### Required fields
    hz: int  # perf profiling frequency (freq mode)
    pid: int  # target process ID
    bin_path: Path  # path to the ELF with DWARF
    base_path: str  # base path to relativize source files
    sample_interval: float  # interval for sample collection

    #### Optional fields
    src_regex: str = ".*"  # grep regex to filter source files
    addr2line: str = "llvm-addr2line-14"
    sample_mode: str = "freq"  # "freq" or "period"
    period: Optional[int] = None  # period for event-based sampling
    event: str = "instructions:u"  # perf event when using period mode
    # Enable debug output
    debug: bool = False


def parse_stacks(lines: List[str], bin_name: Optional[str]) -> List[str]:
    """
    Parse perf script text into a stack of IPs, filtering frames by binary
    basename.
    Returns List[str] where the list is the sample's ordered, deduped IPs.
    """
    # lines: stack frames
    # 558aa0e6d248 fast_branch+0x18 (/home/bohrok/research/low-fidelity/...)
    stack: List[str] = []
    for line in lines:
        s = line.rstrip("\n")
        m = STACK_IP_RE.match(s)
        if not m:
            continue
        if bin_name:
            m_bin = FRAME_BIN_RE.search(s)
            if not m_bin:
                continue
            bin_name_found = os.path.basename(m_bin.group(1).strip())
            if bin_name_found != bin_name:
                continue
        if m.group(1) not in stack:
            stack.append(m.group(1))
    return stack


def resolve_ips_addr2line(
    bin_path: Path,
    ips: List[str],
    addr2line: str,
    base_path: str,
    cache: Dict[str, Tuple[str, str, int]],
) -> Dict[str, Tuple[str, str, int]]:
    """
    Resolve many IPs to pretty strings via one addr2line subprocess call.
    Uses/updates an optional cache mapping. Strips ' (discriminator:...)'.
    """

    # Filter out empty IPs - these cause addr2line to output fewer lines than inputs
    # which breaks the zip alignment. Cache them as unresolved immediately.
    valid_ips = []
    for ip in ips:
        if ip == "" or not ip:
            cache[ip] = ("??", "??", -1)
        else:
            valid_ips.append(ip)

    if not valid_ips:
        return cache

    cmd = [addr2line, "-f", "-p", "-e", str(bin_path)]  # no -C
    chunk_size = 1000
    for i in range(0, len(valid_ips), chunk_size):
        chunk = valid_ips[i : i + chunk_size]
        cmd = base_cmd + chunk
        try:
            p = subprocess.run(
                cmd, capture_output=True, text=True, check=False
            )
        except FileNotFoundError:
            # Fill cache with identity mapping for unresolved
            for ip in chunk:
                cache[ip] = ("??", "??", -1)
            continue
        lines = (p.stdout or "").splitlines()
        if not lines:
            for ip in chunk:
                cache[ip] = ("??", "??", -1)
            continue
        for ip, out_line in zip(chunk, lines):
            s = DISCRIM_RE.sub("", out_line.strip())
            if not s or s == "?? ??:0" or s.startswith("??"):
                cache[ip] = ("??", "??", -1)
            else:
                try:
                    func_name, _remain = s.split(" at ")
                except ValueError as e:
                    raise e
                file_path, line = _remain.split(":")
                file_path = os.path.relpath(
                    os.path.normpath(file_path.strip()), base_path
                )
                line = int(line.strip())
                cache[ip] = (file_path, func_name.strip(), line)
    return cache


@dataclass
class PerfDataRaw:
    """Container for raw perf sample data."""

    lines: List[str]  # raw lines from perf script output
    timestamp: float  # epoch time when sample was taken

    def __str__(self) -> str:
        return "\n".join(self.lines) + f"\nTimestamp: {self.timestamp}"


def create_PerfDataRaw(lines: List[str]) -> PerfDataRaw:
    # first line: e.g., "   test 4024605 7426894.922683:     234545 cycles:"
    header = lines[0].strip()
    timestamp = float(header.split()[2].rstrip(":"))
    return PerfDataRaw(lines=lines[1:], timestamp=timestamp)


@dataclass
class PerfData:
    """Container for processed perf sample."""

    stacktrace: List[Tuple[str, int]]  # List of (file_path, line)
    timestamp: float  # epoch time when sample was taken

    def __str__(self) -> str:
        return (
            "\n".join(f"{file}:{line}" for file, line in self.stacktrace)
            + f"\nTimestamp: {self.timestamp}"
        )


def process_sample(
    sample: List[PerfDataRaw],
    cfg: PerfConfig,
    addr_cache: Dict[str, Tuple[str, str, int]],
    debug: bool = False,
) -> List[PerfData]:
    bin_name = os.path.basename(str(cfg.bin_path))
    bin_path = cfg.bin_path
    addr2line = cfg.addr2line
    base_path = cfg.base_path
    src_regex = cfg.src_regex

    if debug:
        logger.debug(f"processing {len(sample)} raw perf data")
    ip_stacks: List[List[str]] = []
    for raw in sample:
        ip_stack = parse_stacks(raw.lines, bin_name=bin_name)
        ip_stacks.append(ip_stack)
    unseen_ips = [
        ip
        for ip_stack in ip_stacks
        for ip in ip_stack
        if addr_cache is None or ip not in addr_cache
    ]
    if debug:
        logger.debug(f"resolving {len(unseen_ips)} unique IPs")
    if unseen_ips:
        addr_cache = resolve_ips_addr2line(
            bin_path, unseen_ips, addr2line, base_path, cache=addr_cache
        )
    if debug:
        logger.debug(f"addr_cache size now {len(addr_cache)}")
        for ip in unseen_ips[:10]:
            logger.debug(f"  {ip} -> {addr_cache.get(ip)}")
    # Apply src_regex filtering
    if debug:
        logger.debug(f"filtering with src_regex={src_regex}")
    src_pat = re.compile(src_regex) if src_regex else None
    perf_datas: List[PerfData] = []
    for raw, ip_stack in zip(sample, ip_stacks):
        stacktrace: List[Tuple[str, int]] = []
        for ip in ip_stack:
            loc = addr_cache.get(ip, ("??", "??", -1))
            if src_pat:
                if src_pat.search(loc[0]):
                    stacktrace.append((loc[0], loc[2]))
                # else:
                #     if debug:
                #         logger.debug(f"filtered out {loc[0]}:{loc[2]}")
            else:
                stacktrace.append((loc[0], loc[2]))
        perf_datas.append(
            PerfData(stacktrace=stacktrace, timestamp=raw.timestamp)
        )
    return perf_datas


class PerfMonitor:
    def __init__(self, cfg: PerfConfig):
        self.cfg = cfg
        self._record_proc: Optional[subprocess.Popen] = None
        self._script_proc: Optional[subprocess.Popen] = None
        self._reader_thread: Optional[threading.Thread] = None
        self.samples: "queue.Queue[Optional[List[PerfDataRaw]]]" = queue.Queue()
        self.sample: List[PerfDataRaw] = []
        self.stop_evt = threading.Event()
        self._processed: set[Path] = set()
        self._addr_cache: Dict[str, Tuple[str, str, int]] = {}
        self.last_sample_time: Optional[float] = None
        self.raw_samples_total = 0

    def _pid_alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            # We may not have permission, but the pid exists
            return True

    #### Helper methods for managing perf subprocesses ####
    # (spawn, read_all, early_exit_guard,
    #  terminate_one, terminate_perf, close_fd_safely)

    def _spawn(
        self,
        cmd: Sequence[str],
        *,
        stdin=None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text: bool = True,
        bufsize: int = 1,
    ) -> subprocess.Popen:
        logger.debug("spawn: %s", " ".join(shlex.quote(x) for x in cmd))
        return subprocess.Popen(  # type: ignore[call-arg]
            cmd,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            text=text,
            bufsize=bufsize,
        )

    def _read_all(self, stream) -> str:
        try:
            return stream.read().strip() if stream else ""
        except Exception:
            return ""

    def _early_exit_guard(
        self, proc: subprocess.Popen, name: str, grace_s: float = _START_GRACE_S
    ) -> bool:
        """
        Return True if still running; otherwise log stderr and return False.
        """
        if grace_s > 0:
            time.sleep(grace_s)
        if proc.poll() is None:
            return True
        rc = proc.returncode
        err = self._read_all(getattr(proc, "stderr", None))
        if err:
            logger.error("%s exited (rc=%s)\nstderr=\n%s", name, rc, err)
        else:
            logger.error("%s exited (rc=%s)", name, rc)
        return False

    def _terminate_one(
        self, proc: Optional[subprocess.Popen], name: str
    ) -> None:
        if not proc:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=_WAIT_TIMEOUT_S)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        logger.debug(
            "%s terminated (rc=%s)", name, proc.returncode if proc else None
        )

    def _terminate_perf(self) -> None:
        # terminate script first (consumer), then record (producer)
        self._terminate_one(self._script_proc, "perf script")
        self._terminate_one(self._record_proc, "perf record")
        self._script_proc = None
        self._record_proc = None

    def _close_fd_safely(self, f) -> None:
        try:
            if f:
                f.close()
        except Exception:
            pass

    #### Methods to start perf subprocesses: record and script ####

    def _start_record_proc(self) -> bool:
        record_cmd = [
            "perf",
            "record",
            "--no-buffering",
            "--call-graph",
            "fp",
            "-o",
            "-",
            "-p",
            str(self.cfg.pid),
        ]
        if self.cfg.sample_mode == "period":
            period = self.cfg.period
            if not period or period <= 0:
                raise ValueError("period mode requires cfg.period > 0")
            record_cmd += ["-e", self.cfg.event, "-c", str(period)]
        else:
            record_cmd += ["-F", str(self.cfg.hz)]
        self._record_proc = self._spawn(
            record_cmd, text=False, bufsize=0
        )  # binary stream
        logger.debug(
            "perf record pid: %s", getattr(self._record_proc, "pid", None)
        )

        # stdout pipe guarantee
        assert (
            self._record_proc.stdout is not None
        ), "record stdout pipe missing"

        # early-exit detection
        if not self._early_exit_guard(self._record_proc, "perf record"):
            self._terminate_perf()
            return False
        return True

    def _start_script_proc(self) -> bool:
        assert (
            self._record_proc is not None
            and self._record_proc.stdout is not None
        )

        script_cmd = ["perf", "script", "-i", "-"]
        self._script_proc = self._spawn(
            script_cmd,
            stdin=self._record_proc.stdout,  # record → script pipe
            text=True,
            bufsize=1,  # line buffered
        )
        logger.debug(
            "perf script pid: %s", getattr(self._script_proc, "pid", None)
        )

        # script stdout guarantee
        assert (
            self._script_proc.stdout is not None
        ), "script stdout pipe missing"

        # Close our copy: so record detects EOF when script exits
        self._close_fd_safely(self._record_proc.stdout)

        # early-exit detection
        if not self._early_exit_guard(self._script_proc, "perf script"):
            self._terminate_perf()
            return False

        # record died in the meantime; check again
        # (helps with root cause analysis)
        if not self._early_exit_guard(
            self._record_proc, "perf record", grace_s=0
        ):
            self._terminate_perf()
            return False

        return True

    #### Reader thread and sample iteration
    # (start_reader_thread, read_loop, emit)

    def _emit(self, data: PerfDataRaw) -> None:
        self.raw_samples_total += 1
        self.sample.append(data)
        assert self.last_sample_time is not None
        if data.timestamp - self.last_sample_time > self.cfg.sample_interval:
            try:
                sample = self.sample
                self.samples.put(sample)
            except queue.Full:
                try:
                    logger.warning(
                        "perf sample queue full; dropping oldest sample"
                    )
                    # drop oldest
                    _ = self.samples.get_nowait()
                    self.samples.put(sample)
                except queue.Empty:
                    pass
            finally:
                self.sample = []
                if self.cfg.debug:
                    logger.debug(
                        f"gathered {len(sample)} between {self.last_sample_time:.2f}s and {data.timestamp:.2f}s"
                    )
                self.last_sample_time = data.timestamp

    def _read_loop(self) -> None:
        assert self._script_proc is not None
        stdout = self._script_proc.stdout
        assert stdout is not None

        current: List[str] = []
        if self.cfg.debug:
            debug_buffer_interval = time.time()
        try:
            for line in stdout:
                if self.cfg.debug and time.time() - debug_buffer_interval > 0.1:
                    debug_buffer_interval = time.time()
                    avail = pipe_bytes_available(stdout.buffer)  # type: ignore
                    if avail > 0:
                        cap = pipe_capacity(stdout.buffer)  # type: ignore
                        logger.debug(
                            f"script->reader pipe: {avail}/{cap} bytes available"
                        )
                line = line.rstrip("\n")
                if not line:
                    if current:
                        perfdata = create_PerfDataRaw(current)
                        if self.last_sample_time is None:
                            self.last_sample_time = perfdata.timestamp
                        self._emit(perfdata)
                        current = []
                    continue
                current.append(line)
            if not self.stop_evt.is_set():
                logger.warning("perf script EOF reached")
            if current:
                assert self.last_sample_time is not None
                self._emit(create_PerfDataRaw(current))

        except Exception as e:
            logger.exception("read loop crashed: %s", e)
        finally:
            # put None to signal termination
            try:
                self.samples.put_nowait(None)
            except queue.Full:
                # if full, drain one and try again
                try:
                    _ = self.samples.get_nowait()
                except queue.Empty:
                    pass
                finally:
                    try:
                        self.samples.put_nowait(None)
                    except Exception:
                        pass

    def _start_reader_thread(self) -> bool:
        # reader already running guard
        if self._reader_thread is not None:
            logger.error("reader already running")
            return False
        # guard that script is alive
        if not self._script_proc or self._script_proc.poll() is not None:
            logger.error("perf script not running; cannot start reader")
            return False

        self.stop_evt.clear()
        self._reader_thread = threading.Thread(
            target=self._read_loop, name="perf-stream-reader", daemon=True
        )
        self._reader_thread.start()
        return True

    #### Starting the full perf pipeline
    def _start_perf_pipeline(self) -> bool:
        if not self._start_record_proc():
            return False
        if not self._start_script_proc():
            return False
        if not self._start_reader_thread():
            return False
        return True

    def __iter__(self) -> Iterator[List[PerfData]]:
        """Iterator over collected samples."""
        while not self.stop_evt.is_set():
            try:
                sample = self.samples.get(timeout=1.0)
                if sample is None:
                    if self.stop_evt.is_set():
                        break
                    continue
                processed_sample: List[PerfData] = process_sample(
                    sample, self.cfg, self._addr_cache, self.cfg.debug
                )
                yield processed_sample
            except queue.Empty:
                continue

    def start(self) -> None:
        self.stop_evt.clear()
        # Guard: check if target pid is alive
        if not self._pid_alive(self.cfg.pid):
            logger.error(
                "target pid %s is not alive; stopping monitor", self.cfg.pid
            )
            self.stop_evt.set()
            return
        # Start a single long-running perf record that will rotate using time-based switch-output
        self._start_perf_pipeline()

    def _drain_samples(self) -> None:
        try:
            while True:
                _ = self.samples.get_nowait()
        except queue.Empty:
            return

    def _join_reader_thread(self) -> None:
        if self._reader_thread:
            self._reader_thread.join(timeout=_WAIT_TIMEOUT_S)
            self._reader_thread = None

    def restart(self, hz: int) -> None:
        logger.info("Restarting perf monitor with hz=%s", hz)
        self.cfg.sample_mode = "freq"
        self.cfg.hz = hz
        self._terminate_perf()
        self._join_reader_thread()
        self.sample = []
        self.last_sample_time = None
        self._drain_samples()
        self._start_perf_pipeline()

    def restart_period(self, period: int, event: Optional[str] = None) -> None:
        logger.info(
            "Restarting perf monitor with period=%s event=%s",
            period,
            event or self.cfg.event,
        )
        self.cfg.sample_mode = "period"
        self.cfg.period = period
        if event:
            self.cfg.event = event
        self._terminate_perf()
        self._join_reader_thread()
        self.sample = []
        self.last_sample_time = None
        self._drain_samples()
        self._start_perf_pipeline()

    def stop(self, kill_target: bool = True) -> None:
        logger.info("Stopping perf monitor")
        self.stop_evt.set()
        self._terminate_perf()
        self._join_reader_thread()
        # kill afl pid too
        if kill_target and self.cfg.pid:
            try:
                os.kill(self.cfg.pid, signal.SIGTERM)
            except Exception as e:
                logger.debug("failed to kill afl pid %s: %s", self.cfg.pid, e)
