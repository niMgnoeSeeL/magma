import argparse
import configparser
import os

from typing import Optional
from pathlib import Path


def load_ini_section(
    ini_path, ap: argparse.ArgumentParser
) -> configparser.SectionProxy:
    cfgp = configparser.ConfigParser()
    read_ok = cfgp.read(ini_path)
    if not read_ok:
        ap.error(f"Failed to read INI: {ini_path}")

    section_name = (
        "perf"
        if cfgp.has_section("perf")
        else ("monitor" if cfgp.has_section("monitor") else None)
    )
    if section_name is None:
        ap.error("INI must contain a [perf] or [monitor] section")
    sec = cfgp[section_name]
    return sec


def _resolve_path(ini_path: Path, value: str) -> Path:
    expanded = Path(os.path.expandvars(value))
    if expanded.is_absolute():
        return expanded
    return (ini_path.parent / expanded).resolve()


def get_path(
    sec: configparser.SectionProxy,
    key: str,
    ini_path: Path,
    default: Optional[str] = None,
) -> Optional[Path]:
    v = sec.get(key, fallback=default)
    return _resolve_path(ini_path, v) if v is not None else None


def get_int(
    sec: configparser.SectionProxy,
    key: str,
    ap: argparse.ArgumentParser,
    required: bool = False,
    default: Optional[int] = None,
) -> Optional[int]:
    if key in sec:
        try:
            return sec.getint(key)
        except ValueError:
            ap.error(f"Invalid int for {key!r} in INI")
    if required and default is None:
        ap.error(f"Missing required int key: {key}")
    return default


def get_float(
    sec: configparser.SectionProxy,
    key: str,
    ap: argparse.ArgumentParser,
    required: bool = False,
    default: Optional[float] = None,
) -> Optional[float]:
    if key in sec:
        try:
            return sec.getfloat(key)
        except ValueError:
            ap.error(f"Invalid float for {key!r} in INI")
    if required and default is None:
        ap.error(f"Missing required float key: {key}")
    return default


def get_str(
    sec: configparser.SectionProxy,
    key: str,
    ap: argparse.ArgumentParser,
    required: bool = False,
    default: Optional[str] = None,
) -> Optional[str]:
    if key in sec:
        return sec.get(key)
    if required and default is None:
        ap.error(f"Missing required key: {key}")
    return default


def get_bool(
    sec: configparser.SectionProxy,
    key: str,
    ap: argparse.ArgumentParser,
    default: bool = False,
) -> bool:
    return sec.getboolean(key, fallback=default)