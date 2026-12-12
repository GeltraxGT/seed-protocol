#!/usr/bin/env python3
"""Benchmark the Seed Protocol core: seed size vs expanded size.

For each species and a few trait sizes, measures encoded seed bytes,
canonical bytes, expanded bytes, the expansion ratio, and median
growth time over repeats. Also proves determinism: growing the same
seed N times yields identical digests, and mutation is deterministic.

Writes bench/results.json and prints a table. Numbers come from the
real core; if the seedprotocol package is not available this exits 2
with a clear message and writes nothing. Never fabricates results.

Usage: python3 bench/benchmark.py [--repeats N] [--out PATH]
"""

import argparse
import json
import platform
import statistics
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

try:
    from seedprotocol import Seed, grow, mutate
except ImportError:
    print(
        "error: seedprotocol core package is not available; "
        "benchmark cannot run (merge the core slice first). "
        "No results written.",
        file=sys.stderr,
    )
    sys.exit(2)

# (species, traits) cases: small / medium / large per species, at the
# trait clamps defined in SPEC.md Section 5.2.
CASES = [
    ("site", {"sections": 1}),
    ("site", {"sections": 6}),
    ("site", {"sections": 12}),
    ("app", {"screens": 1}),
    ("app", {"screens": 8}),
    ("app", {"screens": 24}),
    ("data", {"records": 10}),
    ("data", {"records": 500}),
    ("data", {"records": 5000}),
]

BASE_GENOME = 0x0123456789ABCDEF


def bench_case(index, species, traits, repeats):
    seed = Seed(
        genome=(BASE_GENOME + index) % (2**64),
        species=species,
        traits=dict(traits),
    )
    encoded = seed.encode()
    times = []
    growth = None
    for _ in range(repeats):
        start = time.perf_counter()
        growth = grow(seed)
        times.append(time.perf_counter() - start)
    encoded_bytes = len(encoded.encode("utf-8"))
    return {
        "species": species,
        "traits": dict(traits),
        "genome": "%016x" % seed.genome,
        "encoded_bytes": encoded_bytes,
        "canonical_bytes": len(seed.canonical()),
        "expanded_bytes": growth.expanded_bytes,
        "file_count": len(growth.files),
        "expansion_ratio": round(growth.expanded_bytes / encoded_bytes, 2),
        "median_growth_seconds": round(statistics.median(times), 6),
        "repeats": repeats,
        "growth_digest": growth.digest(),
    }


def determinism_proof(runs):
    """Grow one seed per species `runs` times; all digests must match.

    Also checks mutation determinism: same (seed, rate, mutation_seed)
    twice must give byte-identical encoded children.
    """
    per_species = {}
    all_equal = True
    for species in ("site", "app", "data"):
        seed = Seed(genome=BASE_GENOME, species=species, traits={})
        digests = {grow(seed).digest() for _ in range(runs)}
        per_species[species] = {
            "runs": runs,
            "distinct_digests": len(digests),
            "all_identical": len(digests) == 1,
        }
        all_equal = all_equal and len(digests) == 1

    parent = Seed(
        genome=BASE_GENOME, species="site", traits={"sections": 6}
    )
    child_a = mutate(parent, rate=0.25, mutation_seed=42)
    child_b = mutate(parent, rate=0.25, mutation_seed=42)
    mutation_ok = child_a.encode() == child_b.encode()

    return {
        "growth_runs_per_species": runs,
        "per_species": per_species,
        "growth_all_identical": all_equal,
        "mutation_deterministic": mutation_ok,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5,
                        help="growth repeats per case for median time")
    parser.add_argument("--determinism-runs", type=int, default=20,
                        help="repeated grows per species for the proof")
    parser.add_argument("--out", default=str(REPO_ROOT / "bench" / "results.json"),
                        help="where to write results JSON")
    args = parser.parse_args(argv)
    if args.repeats < 1 or args.determinism_runs < 1:
        parser.error("--repeats and --determinism-runs must be >= 1")

    cases = [
        bench_case(i, species, traits, args.repeats)
        for i, (species, traits) in enumerate(CASES)
    ]
    proof = determinism_proof(args.determinism_runs)

    results = {
        "benchmark": "seed-protocol expansion",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cases": cases,
        "determinism": proof,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(results, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    header = (
        "%-6s %-18s %8s %9s %9s %8s %10s"
        % ("species", "traits", "encoded", "canonical", "expanded",
           "ratio", "median s")
    )
    print(header)
    print("-" * len(header))
    for case in cases:
        trait_text = ",".join(
            "%s=%s" % item for item in sorted(case["traits"].items())
        )
        print(
            "%-6s %-18s %8d %9d %9d %7.2fx %10.6f"
            % (
                case["species"],
                trait_text,
                case["encoded_bytes"],
                case["canonical_bytes"],
                case["expanded_bytes"],
                case["expansion_ratio"],
                case["median_growth_seconds"],
            )
        )
    print(
        "determinism: %d grows/species, all digests identical: %s; "
        "mutation deterministic: %s"
        % (
            proof["growth_runs_per_species"],
            proof["growth_all_identical"],
            proof["mutation_deterministic"],
        )
    )
    print("wrote %s" % out_path)

    if not (proof["growth_all_identical"] and proof["mutation_deterministic"]):
        print("error: determinism proof FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
