import base64
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import unittest
import zlib

from seedprotocol import Growth, Seed, diff_seeds, grow, mutate

ROOT = pathlib.Path(__file__).resolve().parent.parent

SITE_FILES = {"index.html", "styles.css", "app.js", "data.json", "README.md"}
APP_FILES = {"app.json", "screens.json", "theme.css", "README.md"}
DATA_FILES = {"dataset.json", "schema.json", "README.md"}


def make_seed(species="site", genome=0x0123456789ABCDEF, traits=None, **kw):
    return Seed(genome=genome, species=species, traits=traits or {}, **kw)


class SeedValidationTest(unittest.TestCase):
    def test_valid_construction_and_defaults(self):
        seed = Seed(genome=0, species="site")
        self.assertEqual(seed.traits, {})
        self.assertEqual(seed.generation, 0)
        self.assertIsNone(seed.parent)
        self.assertEqual(seed.version, 1)
        Seed(genome=2**64 - 1, species="data",
             traits={"a": 1, "b": 1.5, "c": "x", "d": True})

    def test_invalid_genome(self):
        for genome in (-1, 2**64, 1.5, "42", True, None):
            with self.subTest(genome=genome):
                with self.assertRaises(ValueError):
                    Seed(genome=genome, species="site")

    def test_invalid_species(self):
        for species in ("web", "", "SITE", None, 3):
            with self.subTest(species=species):
                with self.assertRaises(ValueError):
                    Seed(genome=1, species=species)

    def test_invalid_traits(self):
        bad = [
            {"a": [1, 2]},
            {"a": {"nested": 1}},
            {"a": None},
            {"a": float("nan")},
            {"a": float("inf")},
            {1: "x"},
            {"": "x"},
            [("a", 1)],
        ]
        for traits in bad:
            with self.subTest(traits=repr(traits)):
                with self.assertRaises(ValueError):
                    Seed(genome=1, species="site", traits=traits)

    def test_invalid_generation_parent_version(self):
        for kw in ({"generation": -1}, {"generation": 1.5},
                   {"generation": True}, {"parent": ""}, {"parent": 7},
                   {"version": 0}, {"version": 2}, {"version": "1"}):
            with self.subTest(kw=kw):
                with self.assertRaises(ValueError):
                    Seed(genome=1, species="site", **kw)

    def test_traits_are_copied_and_sorted(self):
        traits = {"z": 1, "a": 2}
        seed = Seed(genome=1, species="site", traits=traits)
        traits["z"] = 99
        self.assertEqual(seed.traits, {"a": 2, "z": 1})
        self.assertEqual(list(seed.traits), ["a", "z"])

    def test_frozen(self):
        seed = make_seed()
        with self.assertRaises(Exception):
            seed.genome = 5


class EncodingTest(unittest.TestCase):
    def test_canonical_form(self):
        seed = Seed(genome=42, species="app", traits={"b": 2, "a": "x"},
                    generation=3, parent="abc")
        expected = json.dumps(
            {"genome": 42, "species": "app", "traits": {"a": "x", "b": 2},
             "generation": 3, "parent": "abc", "version": 1},
            sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        self.assertEqual(seed.canonical(), expected)

    def test_fingerprint_is_sha256_of_canonical(self):
        seed = make_seed(traits={"name": "Tëst Ünïcode"})
        self.assertEqual(
            seed.fingerprint(),
            hashlib.sha256(seed.canonical()).hexdigest(),
        )
        self.assertEqual(len(seed.fingerprint()), 64)

    def test_fingerprint_stability_and_sensitivity(self):
        a = make_seed(traits={"x": 1, "y": "two"})
        b = make_seed(traits={"y": "two", "x": 1})  # dict order differs
        self.assertEqual(a.fingerprint(), b.fingerprint())
        self.assertEqual(a, b)
        self.assertNotEqual(
            a.fingerprint(),
            make_seed(traits={"x": 1, "y": "three"}).fingerprint(),
        )
        self.assertNotEqual(
            a.fingerprint(), make_seed(genome=1, traits={"x": 1}).fingerprint()
        )

    def test_encode_decode_round_trip(self):
        seeds = [
            make_seed(),
            make_seed("app", genome=0, traits={"screens": 24}),
            make_seed("data", genome=2**64 - 1,
                      traits={"records": 5000, "ratio": 0.25, "on": True,
                              "label": "Ünïcode ✓"}),
            make_seed(generation=9, parent="f" * 64),
        ]
        for seed in seeds:
            with self.subTest(seed=seed):
                encoded = seed.encode()
                self.assertTrue(encoded.startswith("seed1:"))
                self.assertNotIn("=", encoded)
                decoded = Seed.decode(encoded)
                self.assertEqual(decoded, seed)
                self.assertEqual(decoded.fingerprint(), seed.fingerprint())
                self.assertEqual(decoded.encode(), encoded)

    def test_encode_is_zlib_base64url_of_canonical(self):
        seed = make_seed(traits={"hue": 120})
        payload = seed.encode()[len("seed1:"):]
        raw = zlib.decompress(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
        self.assertEqual(raw, seed.canonical())

    def test_decode_rejects_malformed(self):
        good = make_seed().encode()
        malformed = [
            "",
            "seed1:",
            "seed2:" + good[len("seed1:"):],
            good[len("seed1:"):],
            "seed1:not!base64url",
            "seed1:A",  # invalid base64 length
            "seed1:" + base64.urlsafe_b64encode(b"not zlib").decode().rstrip("="),
            "seed1:" + base64.urlsafe_b64encode(
                zlib.compress(b"not json")).decode().rstrip("="),
            "seed1:" + base64.urlsafe_b64encode(
                zlib.compress(b"[1, 2]")).decode().rstrip("="),
            "seed1:" + base64.urlsafe_b64encode(zlib.compress(json.dumps(
                {"genome": -1, "species": "site"}).encode())
            ).decode().rstrip("="),
            good + "=",          # padding is not part of the format
            good[:-4],           # truncated
            None,
            12345,
        ]
        for text in malformed:
            with self.subTest(text=repr(text)[:60]):
                with self.assertRaises(ValueError):
                    Seed.decode(text)

    def test_decode_rejects_noncanonical_json(self):
        payload = json.dumps(
            {"genome": 1, "species": "site", "traits": {},
             "generation": 0, "parent": None, "version": 1},
            indent=2,  # valid JSON, but not canonical form
        ).encode()
        encoded = "seed1:" + base64.urlsafe_b64encode(
            zlib.compress(payload)).decode().rstrip("=")
        with self.assertRaises(ValueError):
            Seed.decode(encoded)

    def test_to_dict_from_dict_round_trip(self):
        seed = make_seed("data", traits={"records": 10}, generation=2,
                         parent="a" * 64)
        data = seed.to_dict()
        json.dumps(data)  # must be JSON-able
        self.assertEqual(Seed.from_dict(data), seed)
        data["traits"]["records"] = 999  # copy, not a view
        self.assertEqual(seed.traits["records"], 10)

    def test_from_dict_rejects_bad_input(self):
        for data in (None, [], {}, {"genome": 1}, {"species": "site"},
                     {"genome": 1, "species": "site", "surprise": 1},
                     {"genome": 1, "species": "nope"}):
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    Seed.from_dict(data)
        # Optional fields default.
        seed = Seed.from_dict({"genome": 7, "species": "app"})
        self.assertEqual((seed.traits, seed.generation, seed.parent),
                         ({}, 0, None))


class GrowTest(unittest.TestCase):
    def test_species_file_sets(self):
        self.assertEqual(set(grow(make_seed("site")).files), SITE_FILES)
        self.assertEqual(set(grow(make_seed("app")).files), APP_FILES)
        self.assertEqual(set(grow(make_seed("data")).files), DATA_FILES)

    def test_grow_determinism_repeated(self):
        for species in ("site", "app", "data"):
            seed = make_seed(species, traits={"custom": "kept"})
            first, second = grow(seed), grow(seed)
            self.assertEqual(first.files, second.files)
            self.assertEqual(first.digest(), second.digest())
            self.assertEqual(first.manifest, second.manifest)
            self.assertEqual(first.seed_fingerprint, seed.fingerprint())
            self.assertEqual(first.species, species)

    def test_grow_determinism_across_subprocess(self):
        seed = make_seed("site", traits={"sections": 7, "hue": 210})
        expected = grow(seed).digest()
        code = (
            "from seedprotocol import Seed, grow;"
            "print(grow(Seed.decode(%r)).digest())" % seed.encode()
        )
        env = dict(os.environ, PYTHONHASHSEED="12345")
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=str(ROOT), env=env,
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), expected)

    def test_dict_order_does_not_change_growth(self):
        a = grow(make_seed(traits={"one": 1, "two": 2, "hue": 90}))
        b = grow(make_seed(traits={"hue": 90, "two": 2, "one": 1}))
        self.assertEqual(a.files, b.files)
        self.assertEqual(a.digest(), b.digest())

    def test_different_genomes_grow_different_files(self):
        digests = {
            grow(make_seed(genome=g)).digest() for g in range(20)
        }
        self.assertEqual(len(digests), 20)

    def test_expanded_bytes_correctness(self):
        for species in ("site", "app", "data"):
            growth = grow(make_seed(species, traits={"name": "Ünïcode ✓"}))
            self.assertEqual(
                growth.expanded_bytes,
                sum(len(c.encode("utf-8")) for c in growth.files.values()),
            )
            self.assertGreater(growth.expanded_bytes, 1000)

    def test_digest_matches_spec_formula(self):
        growth = grow(make_seed("app"))
        hasher = hashlib.sha256()
        for path in sorted(growth.files):
            hasher.update(path.encode("utf-8"))
            hasher.update(b"\0")
            hasher.update(growth.files[path].encode("utf-8"))
        self.assertEqual(growth.digest(), hasher.hexdigest())

    def test_growth_rejects_wrong_expanded_bytes(self):
        with self.assertRaises(ValueError):
            Growth("f" * 64, "site", "X", {"a.txt": "hello"}, {},
                   expanded_bytes=999)
        growth = Growth("f" * 64, "site", "X", {"a.txt": "héllo"}, {})
        self.assertEqual(growth.expanded_bytes, len("héllo".encode()))

    def test_grow_rejects_non_seed(self):
        with self.assertRaises(TypeError):
            grow({"genome": 1, "species": "site"})

    def test_name_trait_overrides(self):
        for species in ("site", "app", "data"):
            growth = grow(make_seed(species, traits={"name": "My Project"}))
            self.assertEqual(growth.name, "My Project")
            self.assertEqual(growth.manifest["name"], "My Project")
            self.assertIn("My Project", growth.files["README.md"])

    def test_hue_trait_overrides_palette(self):
        growth = grow(make_seed(traits={"hue": 200}))
        self.assertEqual(growth.manifest["hue"], 200)
        self.assertEqual(growth.manifest["palette"]["hue"], 200)
        self.assertIn(growth.manifest["palette"]["primary"],
                      growth.files["styles.css"])
        other = grow(make_seed(traits={"hue": 20}))
        self.assertNotEqual(growth.manifest["palette"],
                            other.manifest["palette"])

    def test_trait_clamping(self):
        cases = [
            ("site", "sections", 0, 1), ("site", "sections", 99, 12),
            ("site", "sections", 5, 5),
            ("app", "screens", -3, 1), ("app", "screens", 100, 24),
            ("data", "records", 0, 1), ("data", "records", 99999, 5000),
            ("site", "hue", -10, 0), ("site", "hue", 720, 359),
        ]
        for species, key, value, expected in cases:
            with self.subTest(species=species, key=key, value=value):
                growth = grow(make_seed(species, traits={key: value}))
                self.assertEqual(
                    growth.manifest["effective_traits"][key], expected)
                self.assertEqual(growth.manifest["traits"][key], value)

    def test_clamped_counts_match_content(self):
        site = grow(make_seed(traits={"sections": 12}))
        data = json.loads(site.files["data.json"])
        self.assertEqual(len(data["sections"]), 12)
        app = grow(make_seed("app", traits={"screens": 24}))
        screens = json.loads(app.files["screens.json"])["screens"]
        self.assertEqual(len(screens), 24)
        dataset = grow(make_seed("data", traits={"records": 40}))
        records = json.loads(dataset.files["dataset.json"])["records"]
        self.assertEqual(len(records), 40)

    def test_unknown_traits_echoed_in_manifest(self):
        traits = {"favourite_colour": "teal", "lucky": 7, "beta": True}
        for species in ("site", "app", "data"):
            growth = grow(make_seed(species, traits=traits))
            self.assertEqual(growth.manifest["unknown_traits"], traits)
            for key, value in traits.items():
                self.assertEqual(growth.manifest["traits"][key], value)

    def test_html_escaping(self):
        evil = '<script>alert("x")</script>'
        growth = grow(make_seed(traits={
            "name": evil, "tagline": "a & b <i>hi</i>"}))
        page = growth.files["index.html"]
        self.assertNotIn(evil, page)
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("a &amp; b &lt;i&gt;hi&lt;/i&gt;", page)
        # JSON keeps the raw value (JSON encoding is its escaping).
        self.assertEqual(json.loads(growth.files["data.json"])["name"], evil)

    def test_site_structure(self):
        growth = grow(make_seed(traits={"sections": 6}))
        data = json.loads(growth.files["data.json"])
        self.assertEqual(data["sections"][0]["kind"], "hero")
        self.assertEqual(data["sections"][-1]["kind"], "cta")
        self.assertIn('href="styles.css"', growth.files["index.html"])
        self.assertIn('src="app.js"', growth.files["index.html"])
        for section in data["sections"]:
            self.assertIn('id="%s"' % section["id"],
                          growth.files["index.html"])

    def test_app_structure(self):
        growth = grow(make_seed("app", traits={"screens": 8}))
        app = json.loads(growth.files["app.json"])
        screens = json.loads(growth.files["screens.json"])["screens"]
        self.assertEqual(app["screen_count"], 8)
        self.assertEqual(screens[0]["kind"], "home")
        self.assertEqual(screens[-1]["kind"], "settings")
        for screen in screens:
            self.assertTrue(screen["components"])
            self.assertTrue(screen["empty_state"])
            self.assertTrue(screen["loading_state"])
        self.assertIn("--primary:", growth.files["theme.css"])

    def test_data_schema_consistency(self):
        domains = set()
        for genome in range(60):
            growth = grow(make_seed("data", genome=genome * 7919,
                                    traits={"records": 25}))
            dataset = json.loads(growth.files["dataset.json"])
            schema = json.loads(growth.files["schema.json"])
            domains.add(dataset["domain"])
            self.assertEqual(dataset["record_count"], 25)
            self.assertEqual(len(dataset["records"]), 25)
            props = (schema["properties"]["records"]["items"]
                     ["properties"])
            ids = set()
            for record in dataset["records"]:
                self.assertEqual(set(record), set(props))
                ids.add(record["id"])
                for key, value in record.items():
                    spec = props[key]
                    if spec["type"] == "string":
                        self.assertIsInstance(value, str)
                    elif spec["type"] == "boolean":
                        self.assertIsInstance(value, bool)
                    elif spec["type"] == "integer":
                        self.assertIsInstance(value, int)
                        self.assertNotIsInstance(value, bool)
                    elif spec["type"] == "number":
                        self.assertIsInstance(value, (int, float))
                    if "enum" in spec:
                        self.assertIn(value, spec["enum"])
                    if "minimum" in spec:
                        self.assertGreaterEqual(value, spec["minimum"])
                        self.assertLessEqual(value, spec["maximum"])
            self.assertEqual(len(ids), 25)
        self.assertGreater(len(domains), 1)

    def test_record_prefix_stability(self):
        few = json.loads(grow(make_seed(
            "data", traits={"records": 5})).files["dataset.json"])
        many = json.loads(grow(make_seed(
            "data", traits={"records": 50})).files["dataset.json"])
        self.assertEqual(few["records"], many["records"][:5])


class MutateTest(unittest.TestCase):
    def test_mutation_determinism(self):
        seed = make_seed(traits={"sections": 6, "name": "Alpha"})
        a = mutate(seed, rate=0.3, mutation_seed=7)
        b = mutate(seed, rate=0.3, mutation_seed=7)
        self.assertEqual(a, b)
        c = mutate(seed, rate=0.3, mutation_seed=8)
        self.assertNotEqual(a.genome, c.genome)

    def test_rate_zero_keeps_genome_and_traits(self):
        seed = make_seed(traits={"sections": 6, "name": "Alpha",
                                 "ratio": 1.5, "on": True})
        mutant = mutate(seed, rate=0, mutation_seed=99)
        self.assertEqual(mutant.genome, seed.genome)
        self.assertEqual(mutant.traits, seed.traits)
        # ...and therefore grows identical files.
        self.assertEqual(grow(mutant).files, grow(seed).files)
        self.assertEqual(grow(mutant).digest(), grow(seed).digest())

    def test_generation_and_parent(self):
        seed = make_seed(generation=4)
        mutant = mutate(seed, rate=0.2, mutation_seed=1)
        self.assertEqual(mutant.generation, 5)
        self.assertEqual(mutant.parent, seed.fingerprint())
        self.assertEqual(mutant.species, seed.species)
        grandchild = mutate(mutant, rate=0.2, mutation_seed=1)
        self.assertEqual(grandchild.generation, 6)
        self.assertEqual(grandchild.parent, mutant.fingerprint())

    def test_rate_validation(self):
        seed = make_seed()
        for rate in (-0.1, 1.1, float("nan"), float("inf"), "0.5", True,
                     None):
            with self.subTest(rate=rate):
                with self.assertRaises(ValueError):
                    mutate(seed, rate=rate)
        mutate(seed, rate=0)
        mutate(seed, rate=1)
        with self.assertRaises(ValueError):
            mutate(seed, mutation_seed=1.5)

    def test_rate_one_flips_every_bit_and_perturbs_traits(self):
        seed = make_seed(traits={"count": 10, "ratio": 2.0,
                                 "label": "hello", "flag": False})
        mutant = mutate(seed, rate=1.0, mutation_seed=3)
        self.assertEqual(mutant.genome, seed.genome ^ (2**64 - 1))
        for key in seed.traits:
            self.assertNotEqual(mutant.traits[key], seed.traits[key],
                                key)

    def test_higher_rate_flips_superset(self):
        seed = make_seed()
        low = mutate(seed, rate=0.1, mutation_seed=5)
        high = mutate(seed, rate=0.6, mutation_seed=5)
        low_flips = seed.genome ^ low.genome
        high_flips = seed.genome ^ high.genome
        self.assertEqual(low_flips & ~high_flips, 0)
        self.assertGreater(bin(high_flips).count("1"),
                           bin(low_flips).count("1"))

    def test_known_traits_stay_in_bounds(self):
        seed = make_seed(traits={"hue": 359, "sections": 12})
        for mutation_seed in range(30):
            mutant = mutate(seed, rate=1.0, mutation_seed=mutation_seed)
            self.assertTrue(0 <= mutant.traits["hue"] <= 359)
            self.assertTrue(1 <= mutant.traits["sections"] <= 12)

    def test_mutant_round_trips(self):
        mutant = mutate(make_seed(traits={"x": "y"}), rate=0.4,
                        mutation_seed=2)
        self.assertEqual(Seed.decode(mutant.encode()), mutant)


class DiffTest(unittest.TestCase):
    def test_diff_identity(self):
        seed = make_seed(traits={"a": 1})
        result = diff_seeds(seed, seed)
        self.assertEqual(result, {
            "genome_hamming": 0,
            "species_changed": False,
            "generation_delta": 0,
            "trait_changes": {},
            "similarity": 1.0,
        })

    def test_diff_ignores_lineage_for_similarity(self):
        a = make_seed(traits={"a": 1})
        b = make_seed(traits={"a": 1}, generation=5, parent="f" * 64)
        result = diff_seeds(a, b)
        self.assertEqual(result["similarity"], 1.0)
        self.assertEqual(result["generation_delta"], 5)

    def test_diff_hamming(self):
        a = make_seed(genome=0)
        b = make_seed(genome=0b1011)
        self.assertEqual(diff_seeds(a, b)["genome_hamming"], 3)
        c = make_seed(genome=2**64 - 1)
        self.assertEqual(diff_seeds(a, c)["genome_hamming"], 64)

    def test_diff_trait_changes(self):
        a = make_seed(traits={"keep": 1, "change": "old", "drop": True})
        b = make_seed(traits={"keep": 1, "change": "new", "add": 3.5})
        result = diff_seeds(a, b)
        self.assertEqual(result["trait_changes"], {
            "add": [None, 3.5],
            "change": ["old", "new"],
            "drop": [True, None],
        })

    def test_diff_species_and_similarity_range(self):
        a = make_seed("site", genome=0, traits={"a": 1})
        b = make_seed("data", genome=2**64 - 1, traits={"b": 2},
                      generation=3)
        result = diff_seeds(a, b)
        self.assertTrue(result["species_changed"])
        self.assertEqual(result["generation_delta"], 3)
        self.assertGreaterEqual(result["similarity"], 0.0)
        self.assertLess(result["similarity"], 0.2)

    def test_similarity_below_one_when_anything_differs(self):
        base = make_seed(genome=100, traits={"a": 1})
        variants = [
            make_seed(genome=101, traits={"a": 1}),
            make_seed("app", genome=100, traits={"a": 1}),
            make_seed(genome=100, traits={"a": 2}),
            make_seed(genome=100, traits={"a": 1, "b": 2}),
            make_seed(genome=100, traits={"a": True}),  # type differs
        ]
        for variant in variants:
            with self.subTest(variant=variant):
                similarity = diff_seeds(base, variant)["similarity"]
                self.assertLess(similarity, 1.0)
                self.assertGreaterEqual(similarity, 0.0)

    def test_diff_rejects_non_seeds(self):
        with self.assertRaises(TypeError):
            diff_seeds(make_seed(), "nope")


if __name__ == "__main__":
    unittest.main()
