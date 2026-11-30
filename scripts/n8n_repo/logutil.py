"""Logging setup and helpers, shared by the entry-point scripts.

Establishes a `-v`/`-vv` verbosity convention: no flag -> WARNING, `-v` ->
INFO, `-vv` -> DEBUG. `write_out`/`write_status` are for output that should
always appear regardless of log level (final results vs. progress updates).
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

DEFAULT_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
LOGGING_FORMAT = "%(asctime)s:%(levelname)s:%(message)s"


def add_verbosity_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-v", action="store_true", default=False, help="print extra info")
    parser.add_argument("-vv", action="store_true", default=False, help="print (more) extra info")


def configure_logging(v: bool, vv: bool) -> None:
    if vv:
        level = logging.DEBUG
    elif v:
        level = logging.INFO
    else:
        level = logging.WARNING
    logging.basicConfig(format=LOGGING_FORMAT, datefmt=DEFAULT_TIME_FORMAT, level=level)


def write_out(message: str) -> None:
    info = {
        "levelname": "OUTPUT",
        "asctime": time.strftime(DEFAULT_TIME_FORMAT, time.localtime()),
        "message": message,
    }
    print(LOGGING_FORMAT % info)


def write_status(message: str) -> None:
    """Write status message to stderr (for progress updates independent of logging)."""
    info = {
        "levelname": "STATUS",
        "asctime": time.strftime(DEFAULT_TIME_FORMAT, time.localtime()),
        "message": message,
    }
    print(LOGGING_FORMAT % info, file=sys.stderr, flush=True)


def log_fatal(msg: str, exit_code: int = -1) -> None:
    logging.critical("Fatal Err: %s", msg)
    sys.exit(exit_code)


def log_warning(msg: str) -> None:
    logging.warning(msg)


def log_error(msg: str) -> None:
    logging.error(msg)


def log_info(msg: str) -> None:
    logging.info(msg)


def log_debug(msg: str) -> None:
    logging.debug(msg)
