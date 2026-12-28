# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


# Windows without Developer Mode or admin rights cannot create symlinks
# (WinError 1314). Symlink tests then skip instead of failing in setup.
_real_symlink = os.symlink


def _symlink_or_skip(*args, **kwargs):
    try:
        return _real_symlink(*args, **kwargs)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip("symlinks need Windows Developer Mode or admin rights")
        raise


@pytest.fixture(autouse=True)
def _skip_without_symlink_privilege(monkeypatch):
    if os.name == "nt":
        monkeypatch.setattr(os, "symlink", _symlink_or_skip)
    yield
