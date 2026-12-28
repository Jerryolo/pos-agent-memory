# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Exclusive creation of new files without following a symlink or Windows reparse point."""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

StrPath = str | Path


def is_redirected(st: os.stat_result) -> bool:
    """True for a symlink or any Windows reparse point (symlink, junction, ...)."""
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def entry_is_redirected(path: StrPath) -> bool:
    try:
        return is_redirected(os.lstat(path))
    except (FileNotFoundError, NotADirectoryError):
        return False


def _resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except RuntimeError as exc:  # symlink loop on Python 3.10-3.12
        raise OSError(errno.ELOOP, "Unsafe file path", os.fspath(path)) from exc


def check_effects_dir(effects: Path, path: Path) -> Path:
    """Return the resolved effects directory recorded when the memory was opened."""
    st = os.lstat(effects)
    resolved = _resolve(effects)
    if not stat.S_ISDIR(st.st_mode) or is_redirected(st) or resolved != effects or path.parent != effects:
        raise OSError(errno.EPERM, "Unsafe effects directory", os.fspath(effects))
    return resolved


def verify_created(path: Path, fd: int | None, expected_dir: Path) -> None:
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode) or is_redirected(st):
        raise OSError(errno.EPERM, "Unsafe created file", os.fspath(path))
    resolved = _resolve(path)
    if resolved.parent != expected_dir or resolved != expected_dir / path.name:
        raise OSError(errno.EPERM, "Created file is outside the expected directory", os.fspath(path))
    if fd is not None:
        opened = os.fstat(fd)
        if opened.st_ino and st.st_ino and (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
            raise OSError(errno.EPERM, "Created file does not match its path", os.fspath(path))


def create_exclusive(path: StrPath, effects: Path | None = None) -> int:
    """Create a new private file and return its descriptor before anything is written to it."""
    p = Path(path)
    expected = check_effects_dir(effects, p) if effects is not None else _resolve(p.parent)
    if os.path.lexists(p):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(p))
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(p, flags, 0o600)
    try:
        if effects is not None:
            check_effects_dir(effects, p)
        verify_created(p, fd, expected)
    except BaseException:
        os.close(fd)
        raise
    return fd
