# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for 0.3.4: LAB vs PoS Standard comparison in README EN/PL/ES."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CASES = {
    "README.md": ("## LAB (this repo) vs PoS Standard", "#lab-this-repo-vs-pos-standard",
                  "Production version: PoS Standard €49 at https://neonai.shop", "## License"),
    "README_PL.md": ("## LAB (to repozytorium) vs PoS Standard", "#lab-to-repozytorium-vs-pos-standard",
                     "Wersja produkcyjna: PoS Standard €49 na https://neonai.shop", "## Licencja"),
    "README_ES.md": ("## LAB (este repositorio) vs PoS Standard", "#lab-este-repositorio-vs-pos-standard",
                     "Versión de producción: PoS Standard €49 en https://neonai.shop", "## Licencia"),
}


class Comparison034(unittest.TestCase):
    def test_section_link_and_line_in_three_languages(self):
        for name, (heading, anchor, line, licence) in CASES.items():
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertEqual(text.count(heading + "\n"), 1, name)
            self.assertIn("](" + anchor + ")", text, name)
            self.assertLess(text.index("](" + anchor + ")"), text.index("## "), name)  # pointer near the top
            self.assertIn(line, text, name)
            self.assertLess(text.index(heading), text.index(licence + "\n"), name)
            section = text[text.index(heading):text.index(licence + "\n")]
            rows = [r for r in section.splitlines() if r.startswith("|")]
            self.assertEqual(len(rows), 6, name)  # header, separator, 4 rows
            self.assertIn("Apache-2.0", section, name)
            self.assertIn("NO-GO", section, name)

    def test_clean_shop_links_only(self):
        for name in CASES:
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("utm_", text.lower(), name)
            for url in re.findall(r"https?://neonai\.shop[^\s)\]>`]*", text):
                self.assertIn(url.rstrip(".,"), ("https://neonai.shop",), f"{name}: {url}")

    def test_no_banned_words_in_comparison(self):
        banned = ("compliant", "certified", "audited", "tamper-proof", "guaranteed", "100%", "bitcoin")
        for name, (heading, _, _, licence) in CASES.items():
            text = (ROOT / name).read_text(encoding="utf-8")
            section = text[text.index(heading):text.index(licence + "\n")].lower()
            for word in banned:
                self.assertNotIn(word, section, f"{name}: {word}")

    def test_audit_status_wording_unchanged(self):
        phrase = ("adversarially tested by the author and QA-tested by other AI models; "
                  "no independent professional security audit yet")
        for name in (*CASES, "SECURITY.md"):
            self.assertIn(phrase, (ROOT / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
