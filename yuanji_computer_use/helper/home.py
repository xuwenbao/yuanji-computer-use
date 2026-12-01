"""Where the helper keeps its files, independent of the directory anyone started it from.

`YUANJI_COMPUTER_USE_HOME` wins, then `JEV_HOME`. Otherwise the directory is
`%LOCALAPPDATA%\\yuanji-computer-use` on Windows, `~/Library/Application Support/yuanji-computer-use`
on macOS, and `~/.local/share/yuanji-computer-use` elsewhere.

An `.env` left in the old `jev` directory is copied once, when the new directory does not have one.
The old directory, its runs, and its log stay where they are.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

_DIR = "yuanji-computer-use"
_LEGACY_DIR = "jev"


class Home:
    """Where yuanji-computer-use keeps its config, runs, and state."""

    @staticmethod
    def _platform_dir(name: str) -> Path:
        if sys.platform == "win32":
            local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
            return Path(local) / name
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / name
        return Path.home() / ".local" / "share" / name

    @staticmethod
    def root() -> Path:
        override = os.environ.get("YUANJI_COMPUTER_USE_HOME", "").strip() or os.environ.get("JEV_HOME", "").strip()
        if override:
            return Path(override)
        return Home._platform_dir(_DIR)

    @staticmethod
    def legacy_root() -> Path:
        """The directory this program used before it was named yuanji-computer-use."""
        return Home._platform_dir(_LEGACY_DIR)

    @staticmethod
    def env_file() -> Path:
        return Home.root() / ".env"

    @staticmethod
    def runs_dir() -> Path:
        return Home.root() / "runs"

    @staticmethod
    def state_dir() -> Path:
        return Home.root() / "state"

    @staticmethod
    def migrate_env() -> None:
        """Copy the old `.env` into the current directory once. A file already there is left alone."""
        dest = Home.env_file()
        if dest.is_file():
            return
        source = Home.legacy_root() / ".env"
        if not source.is_file():
            return
        try:
            if source.resolve() == dest.resolve():
                return
        except OSError:
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
