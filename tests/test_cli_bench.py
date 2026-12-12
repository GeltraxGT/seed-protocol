"""CLI and benchmark tests for Slice B (SPEC/benchmark/CLI).

Skips cleanly when the seedprotocol core package (Slice A) is not yet
merged; the benchmark itself must exit 2 in that case.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

try:
    from seedprotocol import Seed, grow
    CORE_AVAILABLE = True
except ImportError:
    CORE_AVAILABLE = False

SEED_BIN = REPO_ROOT / "bin" / "seed"
BENCHMARK = REPO_ROOT / "bench" / "benchmark.py"
GENOME_HEX = "0123456789abcdef"


def run_cli(*argv, stdin=None):
    return subprocess.run(
        [sys.executable, str(SEED_BIN), *argv],
        input=stdin,
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )


def load_cli_module():
    spec = importlib.util.spec_from_loader(
        "seed_cli",
        loader=importlib.machinery.SourceFileLoader(
            "seed_cli", str(SEED_BIN)
        ),
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(CORE_AVAILABLE, "seedprotocol core not merged yet")
class CliTest(unittest.TestCase):
    def new_seed(self, *extra):
        result = run_cli("new", "--genome", GENOME_HEX, *extra)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_new_is_deterministic_with_genome(self):
        first = self.new_seed("--species", "site", "--trait", "sections=6")
        second = self.new_seed("--species", "site", "--trait", "sections=6")
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("seed1:"))
        seed = Seed.decode(first)
        self.assertEqual(seed.genome, int(GENOME_HEX, 16))
        self.assertEqual(seed.species, "site")
        self.assertEqual(seed.traits, {"sections": 6})

    def test_new_random_genome_still_decodes(self):
        result = run_cli("new", "--species", "data")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Seed.decode(result.stdout.strip()).species, "data")

    def test_trait_coercion(self):
        encoded = self.new_seed(
            "--trait", "count=3",
            "--trait", "ratio=1.5",
            "--trait", "flag=true",
            "--trait", "off=FALSE",
            "--trait", "name=hello",
            "--trait", "neg=-2",
            "--trait", "sci=1e3",
        )
        traits = Seed.decode(encoded).traits
        self.assertEqual(traits["count"], 3)
        self.assertIs(type(traits["count"]), int)
        self.assertEqual(traits["ratio"], 1.5)
        self.assertIs(type(traits["ratio"]), float)
        self.assertIs(traits["flag"], True)
        self.assertIs(traits["off"], False)
        self.assertEqual(traits["name"], "hello")
        self.assertEqual(traits["neg"], -2)
        self.assertEqual(traits["sci"], 1000.0)
        self.assertIs(type(traits["sci"]), float)

    def test_new_invalid_inputs_exit_2(self):
        for argv in (
            ("new", "--species", "planet"),
            ("new", "--genome", "not-hex!"),
            ("new", "--genome", "0123456789abcdef0"),  # 17 digits
            ("new", "--trait", "no-equals-sign"),
            ("new", "--trait", "=value"),
            ("bogus-command",),
            (),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(run_cli(*argv).returncode, 2)

    def test_fingerprint_matches_core(self):
        encoded = self.new_seed()
        result = run_cli("fingerprint", encoded)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(), Seed.decode(encoded).fingerprint()
        )

    def test_fingerprint_invalid_seed_exit_2(self):
        for bad in ("hello", "seed1:not-base64!!", "seed2:AAAA"):
            with self.subTest(bad=bad):
                self.assertEqual(
                    run_cli("fingerprint", bad).returncode, 2
                )

    def test_grow_prints_manifest_json(self):
        encoded = self.new_seed("--trait", "sections=3")
        result = run_cli("grow", encoded)
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads(result.stdout)
        self.assertIsInstance(manifest, dict)
        self.assertEqual(manifest, grow(Seed.decode(encoded)).manifest)

    def test_grow_out_writes_files_and_summary(self):
        encoded = self.new_seed("--species", "site")
        growth = grow(Seed.decode(encoded))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "site"
            result = run_cli("grow", encoded, "--out", str(out))
            self.assertEqual(result.returncode, 0, result.stderr)
            for rel_path, content in growth.files.items():
                written = out / rel_path
                self.assertTrue(written.is_file(), rel_path)
                self.assertEqual(
                    written.read_text(encoding="utf-8"), content
                )
                self.assertIn(rel_path, result.stdout)
            self.assertIn("total:", result.stdout)
            self.assertIn(str(growth.expanded_bytes), result.stdout)

    def test_grow_from_json_file_and_stdin(self):
        seed = Seed(
            genome=int(GENOME_HEX, 16), species="app",
            traits={"screens": 4},
        )
        with tempfile.TemporaryDirectory() as tmp:
            seed_file = Path(tmp) / "seed.json"
            seed_file.write_text(json.dumps(seed.to_dict()), encoding="utf-8")
            from_file = run_cli("grow", str(seed_file))
            self.assertEqual(from_file.returncode, 0, from_file.stderr)
            self.assertEqual(
                json.loads(from_file.stdout), grow(seed).manifest
            )
        from_stdin = run_cli("grow", "-", stdin=seed.encode() + "\n")
        self.assertEqual(from_stdin.returncode, 0, from_stdin.stderr)
        self.assertEqual(json.loads(from_stdin.stdout), grow(seed).manifest)

    def test_grow_missing_file_exit_1(self):
        result = run_cli("grow", "/nonexistent/definitely/seed.json")
        self.assertEqual(result.returncode, 1)

    def test_grow_invalid_seed_exit_2(self):
        self.assertEqual(run_cli("grow", "seed1:!!!").returncode, 2)

    def test_grow_out_refuses_path_escape(self):
        cli = load_cli_module()
        encoded = self.new_seed()
        evil = SimpleNamespace(
            species="site",
            name="evil",
            manifest={},
            files={"../escape.txt": "pwned", "index.html": "ok"},
            expanded_bytes=8,
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir()
            with mock.patch.object(cli, "grow", return_value=evil):
                code = cli.main(["grow", encoded, "--out", str(out)])
            self.assertEqual(code, 2)
            self.assertFalse((Path(tmp) / "escape.txt").exists())
            # Nothing at all is written when an escape is refused.
            self.assertEqual(list(out.iterdir()), [])

    def test_grow_out_refuses_symlink_escape(self):
        cli = load_cli_module()
        encoded = self.new_seed()
        evil = SimpleNamespace(
            species="site",
            name="evil",
            manifest={},
            files={"link/escape.txt": "pwned"},
            expanded_bytes=5,
        )
        with tempfile.TemporaryDirectory() as tmp:
            outside = Path(tmp) / "outside"
            outside.mkdir()
            out = Path(tmp) / "out"
            out.mkdir()
            try:
                os.symlink(outside, out / "link")
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            with mock.patch.object(cli, "grow", return_value=evil):
                code = cli.main(["grow", encoded, "--out", str(out)])
            self.assertEqual(code, 2)
            self.assertFalse((outside / "escape.txt").exists())

    def test_mutate_deterministic_and_lineage(self):
        encoded = self.new_seed("--trait", "sections=6")
        argv = ("mutate", encoded, "--rate", "0.25", "--mutation-seed", "7")
        first = run_cli(*argv)
        second = run_cli(*argv)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        child = Seed.decode(first.stdout.strip())
        parent = Seed.decode(encoded)
        self.assertEqual(child.generation, parent.generation + 1)
        self.assertEqual(child.parent, parent.fingerprint())
        self.assertEqual(child.species, parent.species)

    def test_mutate_invalid_rate_exit_2(self):
        encoded = self.new_seed()
        for rate in ("-0.1", "1.5", "banana"):
            with self.subTest(rate=rate):
                result = run_cli("mutate", encoded, "--rate", rate)
                self.assertEqual(result.returncode, 2)

    def test_diff_identical_and_different(self):
        encoded = self.new_seed("--trait", "sections=6")
        same = run_cli("diff", encoded, encoded)
        self.assertEqual(same.returncode, 0, same.stderr)
        report = json.loads(same.stdout)
        self.assertEqual(report["genome_hamming"], 0)
        self.assertFalse(report["species_changed"])
        self.assertEqual(report["trait_changes"], {})
        self.assertEqual(report["similarity"], 1.0)

        other = self.new_seed(
            "--species", "data", "--trait", "records=10"
        )
        # Same genome via --genome, so hamming is 0 but species/traits differ.
        diff = run_cli("diff", encoded, other)
        self.assertEqual(diff.returncode, 0, diff.stderr)
        report = json.loads(diff.stdout)
        self.assertTrue(report["species_changed"])
        self.assertIn("sections", report["trait_changes"])
        self.assertIn("records", report["trait_changes"])
        self.assertLess(report["similarity"], 1.0)
        self.assertGreaterEqual(report["similarity"], 0.0)

    def test_diff_invalid_seed_exit_2(self):
        encoded = self.new_seed()
        self.assertEqual(run_cli("diff", encoded, "nope").returncode, 2)

    def test_bin_seed_is_executable(self):
        self.assertTrue(os.access(SEED_BIN, os.X_OK))


@unittest.skipUnless(CORE_AVAILABLE, "seedprotocol core not merged yet")
class BenchmarkTest(unittest.TestCase):
    def test_benchmark_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results.json"
            result = subprocess.run(
                [
                    sys.executable, str(BENCHMARK),
                    "--repeats", "2",
                    "--determinism-runs", "3",
                    "--out", str(out),
                ],
                capture_output=True,
                text=True,
                cwd=str(REPO_ROOT),
                timeout=300,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            results = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len(results["cases"]), 9)
            species = {case["species"] for case in results["cases"]}
            self.assertEqual(species, {"site", "app", "data"})
            for case in results["cases"]:
                self.assertGreater(case["encoded_bytes"], 0)
                self.assertGreater(case["canonical_bytes"], 0)
                self.assertGreater(case["expanded_bytes"], 0)
                self.assertGreater(case["expansion_ratio"], 0)
                self.assertGreaterEqual(case["median_growth_seconds"], 0)
            proof = results["determinism"]
            self.assertTrue(proof["growth_all_identical"])
            self.assertTrue(proof["mutation_deterministic"])
            self.assertIn("determinism:", result.stdout)


if __name__ == "__main__":
    unittest.main()
