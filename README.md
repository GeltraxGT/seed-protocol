# Seed Protocol

Tiny seed grows whole app. A seed of about **140 bytes** — a 64-bit
genome, a species, and a few traits — plus deterministic growth rules
expands into a full site, app skeleton, or dataset. Same seed, same
growth, byte for byte, every time. Mutations create variants; seed
diffing measures how far apart two seeds are.

**Live demo:** https://geltraxgt.github.io/seed-protocol/
**Spec:** [SPEC.md](SPEC.md)

![Demo](docs/screenshots/demo.png)
![Seed growing](docs/screenshots/grow.gif)

## The idea

Procedural generation as a protocol. The seed is the whole input:

```
seed1:eNodjTEOgzAQBP-y9RU-cILxbyy0iiwRg3yXNIi_B9LNNDMHXmzsxevWkIPcur2JrBpDmDQmncdh1DnF9BDspbM5cvusq8B2LpWGDKtOCLyX6pcfMC538uLnKfiy23-g5w-5uyO7
```

That string (137 bytes) grows into an 18.6 KB site — name, palette,
layout, sections, working CSS/JS, and a data mirror — deterministically.
Send the seed, not the site. Anyone with the growth rules regrows the
identical files; the fingerprint (sha256 of the canonical seed) and the
growth digest prove you grew the same thing.

Three species:

- **site** — `index.html`, `styles.css`, `app.js`, `data.json`, `README.md`
- **app** — `app.json`, `screens.json`, `theme.css`, `README.md`
- **data** — `dataset.json`, `schema.json`, `README.md`

Traits steer growth (`name`, `hue`, `sections`, `screens`, `records`,
plus anything else you invent — unknown traits are preserved and echoed
in the manifest). `mutate` flips genome bits and perturbs traits at a
controlled rate, recording generation and parent fingerprint, so a
lineage of variants is itself reproducible. `diff` reports genome
hamming distance, trait changes, and a similarity score.

## Quickstart

```sh
git clone https://github.com/GeltraxGT/seed-protocol.git
cd seed-protocol

S=$(./bin/seed new --species site --genome 9e3779b97f4a7c15 --trait sections=6)
./bin/seed fingerprint "$S"
./bin/seed grow "$S" --out /tmp/my-site   # writes the grown files
M=$(./bin/seed mutate "$S" --rate 0.1 --mutation-seed 7)
./bin/seed diff "$S" "$M"
python3 bench/benchmark.py
python3 -m unittest discover -s tests
```

Python standard library only. Exit codes: 0 ok, 2 invalid input, 1 I/O error.

## Benchmark

Real run, `bench/results.json` (regenerate with `python3 bench/benchmark.py`):

| species | traits | seed encoded | expanded | ratio | median growth |
|---|---|---:|---:|---:|---:|
| site | sections=1 | 137 B | 9,874 B | 72× | 0.29 ms |
| site | sections=6 | 137 B | 18,521 B | 135× | 0.51 ms |
| site | sections=12 | 141 B | 29,895 B | 212× | 0.91 ms |
| app | screens=8 | 138 B | 14,287 B | 104× | 0.81 ms |
| app | screens=24 | 136 B | 30,489 B | 224× | 1.70 ms |
| data | records=500 | 142 B | 139,836 B | 985× | 12.9 ms |
| data | records=5000 | 144 B | 1,163,087 B | 8,077× | 184 ms |

Determinism proof in the same run: 20 grows per species, all digests
identical; mutation deterministic. Tests also verify determinism across
processes under a different `PYTHONHASHSEED`.

The honest reading: the ratio is real but it is not magic. A seed is
compression by shared rules — the growth rules (word banks, layouts,
schemas) are the bulk of the system, and both sides must already have
them. What the seed buys is that the *variable* part of a site/app/
dataset travels in ~140 bytes and regrows identically anywhere.

## How determinism works

SplitMix64 streams seeded from the genome plus a per-stream label hash.
No `random` module, no time, no `hash()`, sorted trait processing.
Canonical seed encoding is sorted-key compact JSON; the compact form is
`seed1:` + base64url(zlib(canonical)). See [SPEC.md](SPEC.md) for the
full format, mutation semantics, and security considerations.

## Honest limits

- Generated content is procedural filler with bounded quality — coherent
  structure, names, palettes and copy from word banks, not designed
  content. Nobody should ship a grown site as-is.
- The demo page is an in-browser simulation mirroring the concept; it is
  not byte-identical to the Python core (labelled on the page).
- Seeds are not secrets and not encryption: anyone with the rules can
  grow, mutate, or forge a seed. The fingerprint proves identity, not
  authorship.
- Growth rules are versioned with the seed format (`version: 1`); a
  future rules change must bump the version or old seeds regrow
  differently.
- Single implementation, Python stdlib reference; dataset growth is
  linear in records and held in memory.

## Future work

Seed registries with signed lineage, cross-language growth engines
pinned by test vectors, trait schemas per species, seed breeding
(crossover of two genomes), and growth-rule versioning with migration.

MIT licence. Part of the crazy-concepts series: spec, working
implementation, honest benchmark.
