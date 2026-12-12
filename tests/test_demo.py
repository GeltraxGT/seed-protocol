"""Static checks for the Slice C web demo (no browser, no execution)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
FILES = {"index.html": WEB / "index.html", "style.css": WEB / "style.css",
         "seed.js": WEB / "seed.js"}


def read(name):
    return FILES[name].read_text(encoding="utf-8")


class DemoFilesTest(unittest.TestCase):
    def test_files_exist_and_nonempty(self):
        for name, path in FILES.items():
            with self.subTest(file=name):
                self.assertTrue(path.is_file(), f"missing web/{name}")
                self.assertGreater(path.stat().st_size, 500)

    def test_no_external_resources(self):
        # Zero external resources: no http/https references, no protocol-
        # relative URLs, no external fonts/images/scripts/stylesheets.
        for name in FILES:
            text = read(name)
            with self.subTest(file=name):
                self.assertIsNone(re.search(r"https?://", text),
                                  f"external URL in web/{name}")
                self.assertIsNone(re.search(r"""(?:src|href)\s*=\s*["']//""", text))
                self.assertNotIn("@import", text)
                self.assertNotIn("url(", text.replace(" ", "")) if name == "style.css" else None
        html = read("index.html")
        self.assertIn('href="style.css"', html)
        self.assertIn('src="seed.js"', html)
        self.assertNotIn("<img", html)

    def test_honest_label_present(self):
        html = read("index.html").lower()
        self.assertIn("in-browser simulation", html)
        self.assertIn("not", html)
        self.assertIn("byte-identical to the python core", html)
        self.assertIn("not byte-identical", read("seed.js").lower())

    def test_key_element_ids_present(self):
        html = read("index.html")
        for element_id in [
            "loading", "genome-input", "randomise-btn", "species-select",
            "sections-input", "hue-input", "hue-auto", "grow-btn",
            "mutate-btn", "variant-strip", "seed-bytes", "expanded-bytes",
            "ratio", "generation", "parent-lineage", "digest", "status",
            "seed-visual", "growth-stages", "preview", "site-name",
            "file-list", "honest-label", "genome-error",
        ]:
            with self.subTest(id=element_id):
                self.assertIn(f'id="{element_id}"', html)

    def test_accessibility_hooks(self):
        html, css = read("index.html"), read("style.css")
        self.assertIn('aria-live="polite"', html)
        self.assertIn('role="status"', html)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("prefers-reduced-motion", read("seed.js"))
        # Labels bound to controls; status conveyed in words.
        for control in ["genome-input", "species-select", "sections-input", "hue-input"]:
            self.assertIn(f'for="{control}"', html)
        self.assertIn("Status:", read("seed.js"))

    def test_deterministic_engine_markers(self):
        js = read("seed.js")
        self.assertIn("splitMix64", js)
        self.assertIn("BigInt", js)  # 64-bit genome arithmetic
        self.assertIn("mutate", js)
        self.assertIn("variant", js)
        # No nondeterministic generation: Math.random must not drive growth
        # (crypto.getRandomValues is only for the randomise button).
        self.assertNotIn("Math.random", js)
        self.assertIn("crypto.getRandomValues", js)

    def test_no_emoji_ui_icons(self):
        # Rough guard: no common emoji ranges in the markup.
        html = read("index.html")
        self.assertIsNone(re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", html))


if __name__ == "__main__":
    unittest.main()
