"""
logger_setup.py
----------------
Provides a single get_logger() function so every module logs consistently
to both the console and storage/system.log.
"""

import logging
import sys
from config import LOG_FILE_PATH, LOG_LEVEL, LOG_FORMAT

_configured = False


def _configure_root():
    global _configured
    if _configured:
        return

    root = logging.getLogger("uba")
    root.setLevel(LOG_LEVEL)

    formatter = logging.Formatter(LOG_FORMAT)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    root.addHandler(console_handler)

    file_handler = logging.FileHandler(LOG_FILE_PATH, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger, e.g. get_logger('simulator.log_generator')."""
    _configure_root()
    return logging.getLogger(f"uba.{name}")
