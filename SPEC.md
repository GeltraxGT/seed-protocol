# Seed Protocol Specification

```
Status:        Experimental, version 1
Category:      Informational (project-local)
```

> This is an RFC-style specification written for this project. It is
> **not** an IETF document, has not been reviewed by the IETF, and has
> no RFC number. The RFC layout is used only because it is a clear way
> to pin down a format precisely.

## Abstract

A *seed* is a small, self-describing value — a 64-bit genome, a
species, and a set of traits — that deterministically *grows* into a
larger artefact: a static site, an app skeleton, or a dataset. The
same seed always grows byte-identical output. Seeds can be encoded
compactly, fingerprinted, mutated into variants, and diffed to
measure how far apart two seeds are.

A seed is compression by shared rules, not magic: the growth rules
(the code and word banks in the implementation) are the bulk of the
system, and the seed only selects among the outputs those rules can
produce. See Section 11 for honest limits.

## 1. Terminology

The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT",
"SHOULD", "SHOULD NOT", "RECOMMENDED", "MAY", and "OPTIONAL" in this
document are to be interpreted as described in RFC 2119.

- **Seed**: the input value defined in Section 3.
- **Genome**: the seed's 64-bit integer entropy source.
- **Species**: which kind of artefact a seed grows into.
- **Traits**: named parameters that steer growth.
- **Growth**: the artefact produced from a seed (files plus manifest).
- **Fingerprint**: the SHA-256 identity of a seed (Section 4.3).
- **Mutation**: a deterministic derivation of a variant seed.
- **Canonical form**: the unique byte representation of a seed
  (Section 4.1).

## 2. Overview

```
            encode()                 grow()
  Seed ----------------> "seed1:..."      Seed ----------> Growth
    ^                                                     (files +
    | decode()                                             manifest)
    +-------------------- compact text

  Seed --mutate(rate, mutation_seed)--> Seed' (generation + 1)
  Seed, Seed --diff_seeds()--> diff report (incl. similarity)
```

All operations are pure functions of their inputs. Nothing in this
specification requires a network, a clock, or ambient randomness.

## 3. Seed format

A seed has exactly these fields:

| Field        | Type              | Constraints                              |
|--------------|-------------------|------------------------------------------|
| `genome`     | integer           | `0 <= genome < 2**64`                    |
| `species`    | string            | one of `"site"`, `"app"`, `"data"`       |
| `traits`     | object            | string keys; values per Section 5.2      |
| `generation` | integer           | `>= 0`, default `0`                      |
| `parent`     | string or null    | parent fingerprint (Section 4.3) or null, default null |
| `version`    | integer           | default `1`; only `1` is accepted        |

An implementation MUST reject a seed violating any constraint above
(in the reference implementation, with `ValueError` at construction
time). In particular:

- A boolean MUST NOT be accepted where an integer is required, even
  in languages where booleans are a subtype of integers (e.g.
  Python). `genome: true` is invalid.
- `version` values other than `1` MUST be rejected rather than
  silently interpreted, so a future format change cannot be misread
  by a version-1 implementation.
- Trait values MUST be integers, floats, strings, or booleans only.
  Nested objects, arrays, and null trait values are invalid.

Seeds are immutable values. Mutation produces a new seed; it never
modifies its input.

## 4. Encoding

### 4.1 Canonical form

The canonical form of a seed is the UTF-8 encoding of a JSON object
(RFC 8259) containing all six fields, with:

- object keys sorted lexicographically (this applies to the top
  level and to `traits`),
- compact separators (`,` and `:` with no surrounding whitespace),
- no trailing newline.

Example (wrapped for readability; the canonical form is one line):

```json
{"generation":0,"genome":81985529216486895,"parent":null,
 "species":"site","traits":{"sections":6},"version":1}
```

Canonicalisation is what makes fingerprints and round-trips exact:
two seeds with equal fields have identical canonical bytes regardless
of the order in which traits were supplied.

Note on floats: trait floats are serialised with the host language's
shortest round-trip JSON number formatting (Python `json` in the
reference implementation). Implementations in other languages MUST
match that formatting to produce identical canonical bytes for seeds
containing float traits; seeds with only integer, string, and boolean
traits canonicalise identically in any conforming JSON writer that
sorts keys and uses compact separators.

### 4.2 Compact form

The compact (transport) form of a seed is:

```
"seed1:" + base64url( zlib( canonical_bytes ) )
```

where:

- `zlib` is the zlib format of RFC 1950 at the implementation's
  default compression level,
- `base64url` is the URL-safe alphabet of RFC 4648 Section 5,
- padding (`=`) characters MUST be omitted.

Decoding MUST reject, with an error (never a partial seed):

- a missing or different prefix (including a future `seed2:`),
- characters outside the base64url alphabet,
- data that is not a valid zlib stream,
- decompressed data that is not a valid seed object satisfying
  Section 3.

Round-tripping MUST be exact: `decode(encode(seed))` equals `seed`
field for field, including trait value types (an integer trait does
not come back as a float, a boolean does not come back as `1`).

The `seed1:` prefix is a format marker, not a security feature; see
Section 10.

### 4.3 Fingerprint

The fingerprint of a seed is the lowercase hexadecimal SHA-256
digest of its canonical bytes:

```
fingerprint = hex( sha256( canonical_bytes ) )
```

It is 64 hex characters. A child's `parent` field holds its parent
seed's fingerprint, forming a verifiable lineage chain: anyone can
recompute a fingerprint from a seed, but a fingerprint alone does
not reveal the seed (beyond brute-forcing the genome space, which is
why fingerprints are identifiers, not secrets — Section 10).

### 4.4 Dict form

A seed also has a plain JSON-able dict form with the six fields of
Section 3 (`to_dict()` / `Seed.from_dict(d)` in the reference
implementation). The dict form is the same object that is serialised
to produce the canonical form. `from_dict` MUST apply the same
validation as construction.

## 5. Species and traits

### 5.1 Species

| Species  | Grows into       | Files produced                                          |
|----------|------------------|---------------------------------------------------------|
| `"site"` | a static site    | `index.html`, `styles.css`, `app.js`, `data.json`, `README.md` |
| `"app"`  | an app skeleton  | `app.json`, `screens.json`, `theme.css`, `README.md`    |
| `"data"` | a dataset        | `dataset.json`, `schema.json`, `README.md`              |

File paths in a growth are relative, use `/` separators, and never
contain `..` components. File contents are UTF-8 text with `\n` line
endings.

### 5.2 Traits

Trait keys are strings. Trait values are integers, floats, strings,
or booleans. Recognised traits:

| Trait      | Applies to | Meaning                                             |
|------------|------------|-----------------------------------------------------|
| `name`     | all        | Overrides the generated artefact name.              |
| `hue`      | site, app  | Palette hue, `0..359`, overrides the genome-derived hue. |
| `sections` | site       | Section count, clamped to `1..12`.                  |
| `screens`  | app        | Screen count, clamped to `1..24`.                   |
| `records`  | data       | Record count, clamped to `1..5000`.                 |

Rules:

- Size traits (`sections`, `screens`, `records`) are **clamped** to
  their ranges rather than rejected, so an out-of-range trait still
  grows a bounded artefact. The seed itself preserves the original
  trait value; clamping happens at growth time.
- Unknown traits are preserved in the seed and echoed in the growth
  manifest. They are never an error. This lets seeds carry
  application-level annotations the growth rules ignore.
- A trait of the wrong type for its recognised meaning (for example
  `sections: "many"`) MUST NOT crash growth; implementations fall
  back to the genome-derived default for that aspect. (The seed
  remains valid — trait *values* are only constrained by Section 3.)
- Trait-derived strings interpolated into generated HTML MUST be
  HTML-escaped. A `name` trait containing `<script>` grows a site
  that displays that text, not one that executes it.

### 5.3 Growth result

Growing a seed produces a growth value containing:

- `seed_fingerprint`: fingerprint of the seed that was grown,
- `species`: the seed's species,
- `name`: the artefact name (generated, or the `name` trait),
- `files`: map of relative path to text content,
- `manifest`: a JSON-able dict describing the growth, including the
  seed's traits (unknown traits included),
- `expanded_bytes`: sum of the UTF-8 byte lengths of all files.

The **growth digest** is the SHA-256 hex digest over the files in
sorted path order, feeding `path + "\0" + content` (UTF-8) for each
file. Two growths with the same digest have identical paths and
contents.

## 6. Growth determinism

Growth is a pure function of the seed. The same seed MUST produce
byte-identical files and an identical growth digest across runs,
processes, and machines running the same implementation version.

To that end, an implementation:

- MUST NOT use global or ambient randomness (e.g. Python's `random`
  module state), the current time, environment variables, locale, or
  filesystem state as growth inputs;
- MUST NOT let dictionary/hash iteration order influence output —
  iterate in sorted key order wherever order could leak into files;
- SHOULD derive pseudo-random choices from a SplitMix64 stream
  seeded from the genome mixed with a per-stream label hash, so each
  aspect of the artefact (name, palette, sections, records, ...)
  draws from an independent, stable stream. Adding a new stream
  then does not reshuffle the choices of existing streams.

Determinism is per implementation version: a future version may
change word banks or templates and therefore grow different output
from the same seed. The seed `version` field versions the *seed
format*; growth-rule changes are versioned with the implementation
and SHOULD be noted in its changelog. A seed plus an implementation
version is the complete recipe for an artefact.

## 7. Mutation

```
mutate(seed, rate=0.1, mutation_seed=0) -> Seed
```

- `rate` MUST be in `[0, 1]`; anything else is an error.
- Mutation is deterministic given `(seed, rate, mutation_seed)`:
  the same triple always yields the same child, in any process.
  `mutation_seed` selects among the possible mutations at a given
  rate.
- At `rate = 0`, the child's genome and traits are unchanged.
- As `rate` increases, more genome bits are flipped and trait values
  are perturbed more strongly (numeric traits drift, string traits
  may be replaced, boolean traits may toggle). The exact mapping
  from rate to flip probability is implementation-defined, but MUST
  be monotone in expectation: a higher rate produces children that
  are, on average, further from the parent (Section 8).
- The child's `generation` is the parent's `generation + 1`, its
  `parent` is the parent's fingerprint, and its `species` is
  unchanged. Mutation never changes species; growing a different
  kind of artefact is a new seed, not a mutation.
- Even at `rate = 0` the child differs from the parent as a seed
  value (generation and parent changed), so its fingerprint differs.
  Its grown files, however, are identical to the parent's, because
  growth depends on genome, species, and traits.

## 8. Diff and similarity

```
diff_seeds(a, b) -> {
  "genome_hamming":   int,    # bits differing between genomes, 0..64
  "species_changed":  bool,
  "generation_delta": int,    # b.generation - a.generation
  "trait_changes":    {key: [old, new], ...},  # null = absent
  "similarity":       float,  # in [0, 1]
}
```

- `trait_changes` contains exactly the keys whose values differ
  between the two seeds (including keys present on only one side,
  reported with `null` for the missing side).
- `similarity` is in `[0, 1]`, and is `1.0` **if and only if** the
  genome, species, and traits are identical. (Generation and parent
  do not affect similarity: a rate-0 child is maximally similar to
  its parent.) It decreases as genome distance, species change, and
  trait changes accumulate.
- The exact weighting inside `similarity` is implementation-defined
  beyond the properties above. Similarity is a heuristic for ranking
  variants ("which of these children is closest to the parent?"),
  not a metric with interoperable meaning across implementations,
  and MUST NOT be used as a security or identity check — that is
  what fingerprints are for.

## 9. Command-line interface

The reference CLI is `bin/seed`, standard library only:

```
seed new [--species site|app|data] [--genome HEX16] [--trait k=v]...
    Print the encoded seed. Without --genome, a fresh random genome
    is drawn from the operating system's entropy source; this is the
    one intentionally non-deterministic operation in the system.

seed grow <encoded|seed.json|-> [--out DIR]
    Grow a seed given in compact form, as a JSON dict file
    (Section 4.4), or on standard input ("-"). Without --out, print
    the growth manifest as JSON. With --out, write the files under
    DIR and print one summary line per file plus totals.

seed mutate <encoded> [--rate R] [--mutation-seed N]
    Print the mutated seed in compact form.

seed diff <encoded-a> <encoded-b>
    Print the diff report (Section 8) as JSON.

seed fingerprint <encoded>
    Print the seed's fingerprint.
```

Trait values on the command line (`--trait k=v`) are coerced:
`true`/`false` (case-insensitive) become booleans, integer literals
become integers, decimal/exponent literals become floats, and
anything else stays a string. Consequently `--trait name=123` sets
an integer trait, not the string `"123"`; there is no quoting syntax
to force a string that looks like a number.

Exit codes:

| Code | Meaning                                             |
|------|-----------------------------------------------------|
| 0    | Success.                                            |
| 2    | Invalid input or usage (bad seed, bad flag, bad trait, out-of-range rate, refused path escape). |
| 1    | I/O error (unreadable seed file, unwritable output). |

`grow --out DIR` MUST refuse to write any file whose resolved target
path escapes `DIR` — including escapes via `..` components, absolute
paths, or symlinks inside `DIR` pointing outside it — and MUST
report the refusal rather than writing a partial tree silently.
(Conforming growths never contain such paths, Section 5.1; the check
is defence in depth so the CLI stays safe even if fed a growth from
an untrusted or buggy source.)

## 10. Security considerations

- **Seeds are not secrets.** The compact form is compressed, not
  encrypted; anyone holding a seed can decode it, read its traits,
  and grow the artefact. The genome is only 64 bits, so even a
  fingerprint can be brute-forced back to its genome if the species
  and traits are known or guessable. Do not put credentials,
  personal data, or anything sensitive in traits, and do not use a
  seed or fingerprint as a capability, token, or access check.
- **Fingerprints are not signatures.** Anyone can construct a seed
  with any `parent` value. Lineage claims are only as trustworthy as
  the channel that delivered the seed.
- **Generated content is untrusted code.** A grown site contains
  HTML, CSS, and JavaScript. Review it before deploying or executing
  it, exactly as you would any generated code — especially when the
  seed came from someone else, since trait strings flow into the
  output (escaped per Section 5.2, but escaping is not a review).
- **Path escape on `grow --out`.** Writing grown files is the one
  place the system touches the filesystem with seed-derived data.
  The refusal rule in Section 9 MUST be enforced on resolved paths
  so symlinks cannot smuggle writes outside the target directory.
- **Decompression.** A compact seed is zlib data from possibly
  untrusted input. Decoders SHOULD bound the decompressed size (a
  legitimate seed canonical form is small — kilobytes at most) to
  avoid decompression-bomb memory exhaustion, and MUST reject
  malformed streams without partial results (Section 4.2).
- **Resource bounds.** Growth is bounded by the trait clamps of
  Section 5.2 (at most 12 sections, 24 screens, 5000 records), so a
  hostile seed cannot demand unbounded output. Implementations MUST
  keep equivalent bounds.
- **Random genomes.** `seed new` without `--genome` draws from the
  OS entropy source. That randomness is for variety, not security;
  per the first point, the resulting seed must still be treated as
  public data.

## 11. Honest limits

- **Procedural filler.** Generated names, copy, sections, screens,
  and records are assembled from word banks and templates. The
  output is a plausible skeleton or placeholder dataset, not
  designed content, real data, or production-ready copy. Quality is
  bounded by the templates, and every seed of a species produces
  recognisably the same *kind* of artefact.
- **Compression by shared rules.** A seed is tiny only because the
  growth rules — templates, word banks, palette logic, schema
  shapes — are shared in advance and are by far the bulk of the
  system. The seed selects among outputs; it does not contain the
  artefact in any information-theoretic sense beyond that selection.
  Someone without the growth rules cannot reconstruct anything from
  a seed.
- **Entropy bound.** Variety is bounded by the 64-bit genome plus
  trait combinations, and in practice far less: many genomes map to
  artefacts that differ only in name, hue, and filler text. Seeds
  are excellent for reproducible variants, fixtures, demos, and
  sharing a configuration; they are not a substitute for designing
  or writing the real thing.
- **Similarity is a heuristic** (Section 8), and mutation distance
  is monotone only in expectation (Section 7). Neither measures how
  different two grown artefacts *look*; diff the grown files for
  that.
- **Determinism is versioned** (Section 6). A seed archived today
  grows today's artefact only with today's growth rules.

## 12. Versioning

The seed format version is `1`, carried in the `version` field and
in the `seed1:` compact-form prefix. A future incompatible format
MUST use a new version value and prefix, and version-1
implementations MUST reject it cleanly (Sections 3 and 4.2) rather
than misinterpreting it.

## 13. References

- RFC 2119 — Key words for use in RFCs to Indicate Requirement Levels
- RFC 4648 — Base16, Base32, and Base64 Data Encodings (Section 5,
  base64url)
- RFC 1950 — ZLIB Compressed Data Format Specification
- RFC 8259 — The JavaScript Object Notation (JSON) Data Interchange
  Format
- FIPS 180-4 — Secure Hash Standard (SHA-256)
