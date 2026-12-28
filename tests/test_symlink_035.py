# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for 0.3.5: exclusive file creation does not follow links."""

import contextlib
import os
import stat
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_anchor as base

from pos_agent_memory import _safefile, host, witness
from pos_agent_memory.errors import Blocked
from pos_agent_memory.gate import effect_name
from pos_agent_memory.keys import KeyRegistry, Role, Signer
from pos_agent_memory.legacy import LegacyMemory
from pos_agent_memory.memory import AgentMemory, now
from pos_agent_memory.witness import WitnessError

REAL_OPEN = os.open


@contextlib.contextmanager
def simulated_windows(redirect=None):
    """No O_NOFOLLOW, and exclusive open follows a dangling symlink, as seen on Windows."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)

    def windows_open(path, flags, mode=0o777, *args, **kwargs):
        flags = flags & ~nofollow
        if redirect is not None and flags & os.O_EXCL and os.fspath(path) == os.fspath(redirect[0]):
            if not os.path.lexists(path):
                os.symlink(redirect[1], path)
        if flags & os.O_EXCL and os.path.islink(path) and not os.path.exists(path):
            path = os.path.realpath(path)
        return REAL_OPEN(path, flags, mode, *args, **kwargs)

    with patch.object(os, "O_NOFOLLOW", 0, create=True), patch.object(os, "open", side_effect=windows_open):
        yield


class SymlinkEffects035(unittest.TestCase):
    def setUp(self):
        self.f = base.AnchorTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.effects = self.f.args[2]
        self.path = self.effects / effect_name(self.f.ident)
        self.outside = self.f.root / "outside.txt"

    def run_action(self, m=None):
        if m is not None:
            return self.f.execute(m, self.f.grant())
        with contextlib.closing(self.f.open()) as opened:
            return self.f.execute(opened, self.f.grant())

    def assert_wait(self, result):
        self.assertEqual(result, {"verdict": "WAIT", "reason": "Effect uncertain; no retry"})

    def test_dangling_symlink_with_simulated_windows_waits(self):
        self.path.symlink_to(self.outside)
        with simulated_windows():
            with contextlib.closing(self.f.open()) as m:
                self.assert_wait(self.run_action(m))
                self.assertEqual(m.status(self.f.ident)["task"]["state"], "IN_FLIGHT")
        self.assertFalse(os.path.lexists(self.outside))
        self.assertTrue(self.path.is_symlink())

    def test_missing_o_nofollow_with_simulated_windows_waits(self):
        self.path.symlink_to(self.outside)
        with simulated_windows(), patch.object(os, "O_NOFOLLOW", 0, create=True):
            delattr(os, "O_NOFOLLOW")
            self.assert_wait(self.run_action())
        self.assertFalse(os.path.lexists(self.outside))

    def test_existing_target_symlink_keeps_outside_content(self):
        self.outside.write_bytes(b"unchanged")
        self.path.symlink_to(self.outside)
        self.assert_wait(self.run_action())
        self.assertEqual(self.outside.read_bytes(), b"unchanged")

    def test_replaced_effects_directory_waits(self):
        outside_dir = self.f.root / "outside-dir"
        outside_dir.mkdir()
        with contextlib.closing(self.f.open()) as m:
            grant = self.f.grant()
            self.effects.rmdir()
            self.effects.symlink_to(outside_dir, target_is_directory=True)
            try:
                self.assert_wait(self.f.execute(m, grant))
                self.assertEqual(list(outside_dir.iterdir()), [])
            finally:
                self.effects.unlink()
                self.effects.mkdir()

    def test_link_appearing_during_creation_writes_no_content(self):
        with simulated_windows(redirect=(self.f.args[2].resolve() / self.path.name, self.outside)):
            self.assert_wait(self.run_action())
        # The post-creation check runs before any content is written.
        if self.outside.exists():
            self.assertEqual(self.outside.read_bytes(), b"")

    def test_reparse_point_directory_and_normal_effect(self):
        real_lstat = os.lstat
        effects = self.effects.resolve()

        def fake_lstat(path, *args, **kwargs):
            st = real_lstat(path, *args, **kwargs)
            if os.fspath(path) == os.fspath(effects):
                return SimpleNamespace(
                    st_mode=st.st_mode, st_dev=st.st_dev, st_ino=st.st_ino, st_file_attributes=0x400
                )
            return st

        with contextlib.closing(self.f.open()) as m:
            grant = self.f.grant()
            with patch.object(os, "lstat", side_effect=fake_lstat):
                with self.assertRaises(OSError):
                    _safefile.create_exclusive(effects / self.path.name, effects=effects)
            self.assertFalse(os.path.lexists(self.path))
            self.assertEqual(self.f.execute(m, grant)["verdict"], "ACT_NOW")
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.f.note)

    def test_normal_effect_without_o_nofollow(self):
        with simulated_windows():
            self.assertEqual(self.run_action()["verdict"], "ACT_NOW")
        self.assertTrue(stat.S_ISREG(os.lstat(self.path).st_mode))
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.f.note)

    def test_available_o_nofollow_is_passed(self):
        calls = []

        def record(path, flags, mode=0o777, *args, **kwargs):
            if flags & os.O_EXCL and os.fspath(path) == os.fspath(self.path.resolve()):
                calls.append(flags)
            return REAL_OPEN(path, flags, mode, *args, **kwargs)

        with patch.object(os, "open", side_effect=record):
            self.assertEqual(self.run_action()["verdict"], "ACT_NOW")
        self.assertEqual(len(calls), 1)
        flag = getattr(os, "O_NOFOLLOW", 0)
        self.assertEqual(calls[0] & flag, flag)


class OtherCreators035(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.link = self.root / "link"
        self.outside = self.root / "outside"
        self.link.symlink_to(self.outside)
        self.signer = Signer()
        self.reg = KeyRegistry()
        self.reg.add_signer(
            self.signer, valid_from=now() - timedelta(minutes=1), roles={Role.STATE}
        )

    def test_no_creator_writes_through_simulated_windows_dangling_symlink(self):
        head = "sha256:" + "0" * 64
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        client = witness.pub(Ed25519PrivateKey.generate())
        cases = [
            (
                "agent memory",
                lambda: AgentMemory.initialize(
                    self.link, self.root / "witness", self.root / "effects", self.signer, self.reg, "t035"
                ),
                (Blocked, OSError),
            ),
            (
                "agent memory witness",
                lambda: AgentMemory.initialize(
                    self.root / "db", self.link, self.root / "effects", self.signer, self.reg, "t035"
                ),
                (Blocked, OSError),
            ),
            ("legacy", lambda: LegacyMemory.initialize(self.link), (OSError,)),
            ("host", lambda: host._write_private(self.link, b"synthetic data"), (OSError,)),
            ("host root", lambda: host.init_deployment(self.link), (Blocked, OSError)),
            ("witness key", lambda: witness.provision(self.root / "wdb", self.link, "t035", client, head),
             (WitnessError, OSError)),
            ("witness db", lambda: witness.provision(self.link, self.root / "wkey", "t035", client, head),
             (WitnessError, OSError)),
        ]
        for name, action, errors in cases:
            with self.subTest(creator=name), simulated_windows():
                with self.assertRaises(errors):
                    result = action()
                    if hasattr(result, "close"):
                        result.close()
                self.assertFalse(os.path.lexists(self.outside))
                self.assertTrue(self.link.is_symlink())
        self.assertFalse((self.root / "wkey").exists())
        self.assertFalse((self.root / "effects").exists())

    def test_parent_directory_symlink_still_supported(self):
        actual = self.root / "actual"
        actual.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(actual, target_is_directory=True)
        with contextlib.closing(
            AgentMemory.initialize(alias / "db", alias / "witness", alias / "effects", self.signer, self.reg, "t035")
        ) as m:
            self.assertEqual(m.path, actual / "db")
        with contextlib.closing(LegacyMemory.initialize(alias / "legacy")):
            pass
        self.assertTrue((actual / "legacy").is_file())


if __name__ == "__main__":
    unittest.main()
