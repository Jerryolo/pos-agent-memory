# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for 0.3.3: owner-only effects directory and documentation/licence checks."""

import os
import stat
import tempfile
import unittest
from pathlib import Path

import pos_agent_memory
from pos_agent_memory import host
from pos_agent_memory.keys import KeyRegistry, Role, Signer
from pos_agent_memory.memory import AgentMemory

ROOT = Path(__file__).resolve().parents[1]
POSIX = os.name == "posix"


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


class EffectsDirectoryPermissions(unittest.TestCase):
    @unittest.skipUnless(POSIX, "POSIX permission bits")
    def test_init_deployment_effects_dir_is_0700(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "deploy"
            host.init_deployment(root, "t033-chain")
            self.assertEqual(mode(root / "agent" / "effects"), 0o700)
            self.assertEqual(mode(root / "agent"), 0o700)

    @unittest.skipUnless(POSIX, "POSIX permission bits")
    def test_initialize_effects_dir_is_0700_even_with_open_umask(self):
        old = os.umask(0)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                signer = Signer()
                reg = KeyRegistry()
                from datetime import timedelta

                from pos_agent_memory.memory import now

                reg.add_signer(signer, valid_from=now() - timedelta(minutes=1), roles={Role.STATE})
                effects = base / "effects"
                m = AgentMemory.initialize(base / "db", base / "witness", effects, signer, reg, "t033")
                m.close()
                self.assertEqual(mode(effects), 0o700)
        finally:
            os.umask(old)


class DocsAndLicence033(unittest.TestCase):
    def test_version(self):
        self.assertEqual(pos_agent_memory.__version__, "0.3.5")
        self.assertIn('version = "0.3.5"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertTrue((ROOT / "NOTICE").read_text(encoding="utf-8").startswith("PoS Agent Memory 0.3.5\n"))

    def test_no_absolute_never_repeats_claim(self):
        for name, word in (("README.md", "never repeats"), ("README_PL.md", "nigdy nie powtarza"),
                           ("README_ES.md", "nunca repite"), ("pyproject.toml", "never repeats")):
            self.assertNotIn(word, (ROOT / name).read_text(encoding="utf-8").lower(), name)

    def test_scope_and_privacy_notes_in_three_languages(self):
        checks = {
            "README.md": ("The library controls only operations that the application routes through it.",
                          "Do not store personal data"),
            "README_PL.md": ("Biblioteka kontroluje tylko operacje, które aplikacja przez nią przepuszcza.",
                             "Nie zapisuj danych osobowych"),
            "README_ES.md": ("La biblioteca solo controla las operaciones que la aplicación canaliza a través de ella.",
                             "No guardes datos personales"),
        }
        for name, phrases in checks.items():
            text = (ROOT / name).read_text(encoding="utf-8")
            for phrase in phrases:
                self.assertIn(phrase, text, name)

    def test_no_internal_jargon(self):
        for name in ("README.md", "README_PL.md", "README_ES.md", "CHANGELOG.md"):
            text = (ROOT / name).read_text(encoding="utf-8").lower()
            for word in ("jerzy's asus", "this linux box", "round-table", "okrągłego stołu",
                         "ten komputer linux", "laboratorio de jerzy"):
                self.assertNotIn(word, text, f"{name}: {word}")

    def test_license_is_official_apache_text(self):
        import hashlib

        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("do not pertain to any part of", text)
        self.assertIn("of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A", text)
        self.assertIn("Copyright 2026 Jerzy Skiba", text)
        restored = text.replace("Copyright 2026 Jerzy Skiba", "Copyright [yyyy] [name of copyright owner]")
        self.assertEqual(hashlib.sha256(restored.encode()).hexdigest(),
                         "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30")

    def test_spdx_headers(self):
        files = list((ROOT / "src" / "pos_agent_memory").glob("*.py")) + list((ROOT / "tests").glob("*.py"))
        files.append(ROOT / "examples" / "quickstart.py")
        for f in files:
            self.assertIn("SPDX-License-Identifier: Apache-2.0", f.read_text(encoding="utf-8")[:200], f.name)


if __name__ == "__main__":
    unittest.main()
