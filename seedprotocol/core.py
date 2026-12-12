"""Seed Protocol core: deterministic growth from a tiny seed.

A seed is a 64-bit genome plus a species and a small trait dict.
``grow`` expands it into a full site, app skeleton, or dataset using
only deterministic rules: SplitMix64 streams seeded from the genome
plus a per-stream label hash.  No ``random`` module, no wall clock,
no ``hash()`` (which varies with PYTHONHASHSEED), and no dependence
on dict iteration order -- trait keys are always processed sorted.
The same seed therefore grows byte-identical files in any process.

Honest limit: the growth rules are the bulk of the system.  A seed is
compression by shared rules, not magic, and the generated content is
procedural filler with bounded quality.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import re
import zlib
from dataclasses import dataclass, field
from datetime import date, timedelta

__all__ = ["Seed", "Growth", "grow", "mutate", "diff_seeds"]

_MASK64 = (1 << 64) - 1
_SPECIES = ("site", "app", "data")
_MAX_DECODED_BYTES = 1_000_000
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# Bounds for the well-known numeric traits (values are clamped).
_TRAIT_BOUNDS = {
    "hue": (0, 359),
    "sections": (1, 12),
    "screens": (1, 24),
    "records": (1, 5000),
}
_KNOWN_TRAITS = frozenset(_TRAIT_BOUNDS) | {"name", "tagline"}


# ---------------------------------------------------------------------------
# Deterministic randomness: SplitMix64 streams
# ---------------------------------------------------------------------------

def _label_hash(label: str) -> int:
    """Stable 64-bit hash of a stream label (never Python's hash())."""
    digest = hashlib.sha256(label.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little")


class _Stream:
    """A SplitMix64 stream seeded from a value plus a label hash.

    Each labelled stream is independent: drawing more values from one
    stream (say, more sections) never perturbs another stream (say,
    the palette), which keeps growth prefix-stable as counts change.
    """

    __slots__ = ("_state",)

    def __init__(self, seed_value: int, label: str) -> None:
        self._state = (seed_value & _MASK64) ^ _label_hash(label)

    def u64(self) -> int:
        self._state = (self._state + 0x9E3779B97F4A7C15) & _MASK64
        z = self._state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
        return z ^ (z >> 31)

    def below(self, n: int) -> int:
        """Uniform-ish integer in [0, n) via multiply-shift."""
        if n <= 0:
            raise ValueError("below() requires a positive bound")
        return (self.u64() * n) >> 64

    def randint(self, lo: int, hi: int) -> int:
        """Integer in [lo, hi], both ends inclusive."""
        return lo + self.below(hi - lo + 1)

    def uniform(self) -> float:
        """Float in [0, 1) with 53 bits of precision."""
        return (self.u64() >> 11) / float(1 << 53)

    def choice(self, seq):
        return seq[self.below(len(seq))]

    def chance(self, percent: int) -> bool:
        return self.below(100) < percent

    def shuffled(self, seq) -> list:
        items = list(seq)
        for i in range(len(items) - 1, 0, -1):
            j = self.below(i + 1)
            items[i], items[j] = items[j], items[i]
        return items


def _stream(seed: "Seed", label: str) -> _Stream:
    return _Stream(seed.genome, label)


# ---------------------------------------------------------------------------
# Seed
# ---------------------------------------------------------------------------

def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class Seed:
    """A tiny, self-describing seed.

    ``genome`` is the 64-bit entropy source; ``species`` picks the
    growth rules; ``traits`` carries small overrides (``name``,
    ``hue``, ``sections``/``screens``/``records``, ``tagline``) plus
    any unknown traits, which are preserved verbatim.  ``generation``
    and ``parent`` record mutation lineage.
    """

    genome: int = 0
    species: str = "site"
    traits: dict = field(default_factory=dict)
    generation: int = 0
    parent: str | None = None
    version: int = 1

    def __post_init__(self) -> None:
        if not _is_int(self.genome) or not 0 <= self.genome < 2**64:
            raise ValueError("genome must be an int with 0 <= genome < 2**64")
        if self.species not in _SPECIES:
            raise ValueError(
                "species must be one of %r, got %r" % (_SPECIES, self.species)
            )
        if not isinstance(self.traits, dict):
            raise ValueError("traits must be a dict")
        for key, value in self.traits.items():
            if not isinstance(key, str) or not key:
                raise ValueError("trait keys must be non-empty strings")
            if isinstance(value, bool) or isinstance(value, (int, str)):
                pass
            elif isinstance(value, float):
                if not math.isfinite(value):
                    raise ValueError("trait %r must be finite" % key)
            else:
                raise ValueError(
                    "trait %r has unsupported type %s; "
                    "values must be int/float/str/bool"
                    % (key, type(value).__name__)
                )
        if not _is_int(self.generation) or self.generation < 0:
            raise ValueError("generation must be an int >= 0")
        if self.parent is not None and (
            not isinstance(self.parent, str) or not self.parent
        ):
            raise ValueError("parent must be a fingerprint string or None")
        if not _is_int(self.version) or self.version != 1:
            raise ValueError("only seed version 1 is accepted")
        # Defensive copy, stored sorted so iteration order is stable.
        object.__setattr__(
            self, "traits", {k: self.traits[k] for k in sorted(self.traits)}
        )

    def to_dict(self) -> dict:
        """Plain JSON-able dict form (traits copied, keys sorted)."""
        return {
            "genome": self.genome,
            "species": self.species,
            "traits": {k: self.traits[k] for k in sorted(self.traits)},
            "generation": self.generation,
            "parent": self.parent,
            "version": self.version,
        }

    @classmethod
    def from_dict(cls, data) -> "Seed":
        if not isinstance(data, dict):
            raise ValueError("seed dict must be a JSON object")
        allowed = {"genome", "species", "traits", "generation", "parent", "version"}
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise ValueError("unknown seed fields: %s" % ", ".join(unknown))
        if "genome" not in data or "species" not in data:
            raise ValueError("seed dict requires 'genome' and 'species'")
        return cls(
            genome=data["genome"],
            species=data["species"],
            traits=data.get("traits", {}),
            generation=data.get("generation", 0),
            parent=data.get("parent"),
            version=data.get("version", 1),
        )

    def canonical(self) -> bytes:
        """Canonical JSON bytes: sorted keys, compact, UTF-8."""
        text = json.dumps(
            self.to_dict(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        return text.encode("utf-8")

    def fingerprint(self) -> str:
        """sha256 hex digest of the canonical bytes."""
        return hashlib.sha256(self.canonical()).hexdigest()

    def encode(self) -> str:
        """Compact form: ``seed1:`` + base64url(zlib(canonical)), no padding."""
        compressed = zlib.compress(self.canonical(), 9)
        payload = base64.urlsafe_b64encode(compressed).decode("ascii")
        return "seed1:" + payload.rstrip("=")

    @classmethod
    def decode(cls, text) -> "Seed":
        """Inverse of :meth:`encode`; raises ValueError on malformed input."""
        if not isinstance(text, str):
            raise ValueError("encoded seed must be a string")
        text = text.strip()
        if not text.startswith("seed1:"):
            raise ValueError("encoded seed must start with 'seed1:'")
        payload = text[len("seed1:"):]
        if not payload or not _B64URL_RE.match(payload):
            raise ValueError("encoded seed payload is not base64url")
        if len(payload) % 4 == 1:
            raise ValueError("encoded seed payload has an invalid length")
        padded = payload + "=" * (-len(payload) % 4)
        try:
            compressed = base64.urlsafe_b64decode(padded.encode("ascii"))
        except Exception as exc:  # binascii.Error and friends
            raise ValueError("encoded seed payload does not decode") from exc
        try:
            inflater = zlib.decompressobj()
            raw = inflater.decompress(compressed, _MAX_DECODED_BYTES + 1)
            raw += inflater.flush()
        except zlib.error as exc:
            raise ValueError("encoded seed payload is not valid zlib data") from exc
        if len(raw) > _MAX_DECODED_BYTES:
            raise ValueError("decoded seed is implausibly large")
        if not inflater.eof or inflater.unused_data:
            raise ValueError("encoded seed payload has trailing or truncated data")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("decoded seed is not valid UTF-8 JSON") from exc
        seed = cls.from_dict(data)  # ValueError propagates
        if seed.canonical() != raw:
            raise ValueError("decoded seed is not in canonical form")
        return seed


# ---------------------------------------------------------------------------
# Growth
# ---------------------------------------------------------------------------

@dataclass
class Growth:
    """The expanded form of a seed: a small tree of text files."""

    seed_fingerprint: str
    species: str
    name: str
    files: dict
    manifest: dict
    expanded_bytes: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.files, dict) or not all(
            isinstance(p, str) and isinstance(c, str)
            for p, c in self.files.items()
        ):
            raise ValueError("files must map str paths to str contents")
        self.files = {p: self.files[p] for p in sorted(self.files)}
        actual = sum(len(c.encode("utf-8")) for c in self.files.values())
        if self.expanded_bytes is None:
            self.expanded_bytes = actual
        elif self.expanded_bytes != actual:
            raise ValueError(
                "expanded_bytes %r does not match file contents (%d)"
                % (self.expanded_bytes, actual)
            )

    def digest(self) -> str:
        """sha256 over sorted ``path + "\\0" + content`` entries."""
        hasher = hashlib.sha256()
        for path in sorted(self.files):
            hasher.update(path.encode("utf-8"))
            hasher.update(b"\0")
            hasher.update(self.files[path].encode("utf-8"))
        return hasher.hexdigest()


# ---------------------------------------------------------------------------
# Shared generation helpers
# ---------------------------------------------------------------------------

def _clamp(value: int, lo: int, hi: int) -> int:
    return lo if value < lo else hi if value > hi else value


def _numeric_trait(seed: Seed, key: str):
    """Trait value as a number, or None if absent/not numeric.

    Accepts ints, floats, and numeric strings (CLI-friendly); bools
    are not numbers here.
    """
    value = seed.traits.get(key)
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip(), 10)
        except ValueError:
            try:
                number = float(value.strip())
            except ValueError:
                return None
            return number if math.isfinite(number) else None
    return None


def _count_trait(seed: Seed, key: str, default: int) -> int:
    lo, hi = _TRAIT_BOUNDS[key]
    value = _numeric_trait(seed, key)
    if value is None:
        return _clamp(default, lo, hi)
    return _clamp(int(value), lo, hi)


def _hue(seed: Seed) -> int:
    value = _numeric_trait(seed, "hue")
    if value is None:
        return _stream(seed, "palette:hue").below(360)
    return _clamp(int(value), 0, 359)


def _hsl_hex(hue: float, saturation: float, lightness: float) -> str:
    """HSL (hue degrees, s/l in [0,1]) to ``#rrggbb``, integer math only
    at the final rounding step so results are process-stable."""
    h = (hue % 360.0) / 360.0
    if saturation == 0:
        r = g = b = lightness
    else:
        q = (
            lightness * (1.0 + saturation)
            if lightness < 0.5
            else lightness + saturation - lightness * saturation
        )
        p = 2.0 * lightness - q

        def channel(t: float) -> float:
            t %= 1.0
            if t < 1.0 / 6.0:
                return p + (q - p) * 6.0 * t
            if t < 1.0 / 2.0:
                return q
            if t < 2.0 / 3.0:
                return p + (q - p) * (2.0 / 3.0 - t) * 6.0
            return p

        r, g, b = channel(h + 1.0 / 3.0), channel(h), channel(h - 1.0 / 3.0)
    return "#%02x%02x%02x" % (
        int(r * 255.0 + 0.5),
        int(g * 255.0 + 0.5),
        int(b * 255.0 + 0.5),
    )


def _palette(hue: int) -> dict:
    """A coherent palette derived from a single hue."""
    return {
        "hue": hue,
        "primary": _hsl_hex(hue, 0.62, 0.42),
        "primary_dark": _hsl_hex(hue, 0.66, 0.30),
        "accent": _hsl_hex(hue + 42, 0.78, 0.52),
        "secondary": _hsl_hex(hue + 180, 0.45, 0.45),
        "background": _hsl_hex(hue, 0.45, 0.96),
        "surface": _hsl_hex(hue, 0.60, 0.99),
        "ink": _hsl_hex(hue, 0.35, 0.14),
        "muted": _hsl_hex(hue, 0.18, 0.42),
        "line": _hsl_hex(hue, 0.30, 0.86),
    }


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "seed"


def _esc(text) -> str:
    return html.escape(str(text), quote=True)


def _md_line(text) -> str:
    """One-line Markdown-safe rendering (no heading/list injection)."""
    return " ".join(str(text).split())


def _json_text(data) -> str:
    return (
        json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)
        + "\n"
    )


# ---------------------------------------------------------------------------
# Word banks
# ---------------------------------------------------------------------------

_ADJECTIVES = (
    "Amber", "Quiet", "Velvet", "North", "Golden", "Hidden", "Bright",
    "Cedar", "Solar", "Lunar", "Coral", "Iron", "Paper", "Glass",
    "Willow", "Ember", "Harbor", "Meadow", "Cobalt", "Ivory", "Juniper",
    "Copper", "Silent", "Rapid", "Gentle", "Polar", "Saffron", "Tidal",
    "Verdant", "Woven", "Zephyr", "Onyx",
)
_NOUNS = (
    "Harbor", "Atlas", "Garden", "Signal", "Meadow", "Compass", "Lantern",
    "Archive", "Voyage", "Studio", "Orchard", "Beacon", "Circuit",
    "Meadowlark", "Summit", "Workshop", "Tidepool", "Library", "Foundry",
    "Observatory", "Market", "Trailhead", "Conservatory", "Dockyard",
    "Greenhouse", "Postbox", "Waterwheel", "Lookout", "Apiary", "Kiln",
    "Marquee", "Switchboard",
)
_TOPICS = (
    "small teams", "independent makers", "busy households", "local clubs",
    "field researchers", "solo founders", "community libraries",
    "weekend gardeners", "touring musicians", "neighbourhood bakers",
    "open-source maintainers", "school clubs", "harbour volunteers",
    "night-market vendors", "trail crews", "home archivists",
)
_BENEFITS = (
    "plan the week in minutes", "keep every detail in one place",
    "share progress without the busywork", "spot problems early",
    "turn scattered notes into a clear next step",
    "stay organised on the move", "make handovers painless",
    "see the whole picture at a glance", "cut repetitive admin",
    "welcome newcomers with confidence", "keep records you can trust",
    "finish the day with a tidy list",
)
_FEATURES = (
    ("Live overview", "A single screen that shows what changed, what is "
     "waiting, and what needs a decision first."),
    ("Gentle reminders", "Nudges arrive before deadlines, never after, "
     "and quiet hours are respected by default."),
    ("Shared lists", "Invite people with a link; everyone sees the same "
     "list, updated the moment something moves."),
    ("Offline first", "Work on a train, in a field, or under a tin roof. "
     "Everything syncs when a connection returns."),
    ("Search that understands", "Find entries by person, place, or the "
     "words you half-remember typing."),
    ("History you can audit", "Every change is recorded with who made it "
     "and when, so nothing is ever a mystery."),
    ("Templates for repeat work", "Save a good setup once and reuse it "
     "for the next project, trip, or term."),
    ("Exports without lock-in", "Take your data as plain JSON or CSV "
     "whenever you like. No ransom notes."),
    ("Roles and permissions", "Owners, editors, and viewers each see "
     "exactly what they should."),
    ("Weekly digest", "One calm summary instead of forty notifications "
     "competing for attention."),
    ("Keyboard friendly", "Every action has a shortcut, and focus is "
     "always visible."),
    ("Accessible by default", "Readable contrast, generous targets, and "
     "status shown in words, not colour alone."),
)
_STEPS = (
    ("Start with a seed", "Pick a starting point and answer three short "
     "questions. No blank-page dread."),
    ("Make it yours", "Rename things, adjust the colours, and switch off "
     "anything you do not need."),
    ("Invite your people", "Share a link. Guests can look around before "
     "they commit to an account."),
    ("Grow at your pace", "Add sections, screens, or records as the "
     "work grows. Nothing needs rebuilding."),
    ("Review and refine", "A weekly summary shows what is thriving and "
     "what could use a trim."),
)
_QUOTES = (
    ("It replaced three spreadsheets and a group chat we all muted.",
     "Priya, club secretary"),
    ("The first tool our whole team actually opened every morning.",
     "Marcus, operations lead"),
    ("Setup took an afternoon. The tidy-up it saved took a year.",
     "Elena, studio manager"),
    ("Calm, clear, and honest about what it does. Rare combination.",
     "Tom, field researcher"),
    ("New volunteers are useful on day one now, not week three.",
     "Aisha, harbour coordinator"),
    ("I trust the history view more than my own memory.",
     "Jonas, archivist"),
)
_FAQS = (
    ("Do I need an account to look around?",
     "No. Guests can browse a read-only view; an account is only needed "
     "to make changes."),
    ("What happens to my data if I leave?",
     "Export everything as JSON or CSV at any time. Deleting your "
     "workspace removes it from our servers."),
    ("Does it work offline?",
     "Yes. Changes queue locally and sync when you are back online; "
     "conflicts are shown, never silently merged."),
    ("Can I change the colours and name?",
     "Both are traits of your seed. Change them and regrow; your "
     "content and history stay put."),
    ("How is pricing structured?",
     "Free for small groups, a flat rate for larger ones. No per-seat "
     "surprises."),
    ("Is there an API?",
     "A small, documented JSON API covers everything the interface can "
     "do."),
)
_PLANS = (
    ("Starter", 0, "For trying things out",
     ("Up to 3 projects", "Shared lists", "Community support")),
    ("Studio", 12, "For teams that ship weekly",
     ("Unlimited projects", "Roles and permissions", "Weekly digest",
      "Priority support")),
    ("Collective", 29, "For federations and clubs",
     ("Multiple workspaces", "Audit history", "API access",
      "Onboarding help")),
)
_TAGLINES = (
    "A calmer way for {topic} to {benefit}.",
    "Built so {topic} can {benefit} without the spreadsheet sprawl.",
    "One tidy home where {topic} {benefit}.",
    "Less admin, more momentum: {topic} {benefit} here.",
    "The small, honest tool that helps {topic} {benefit}.",
)
_HEADLINES = (
    "Everything in one calm place",
    "Start small. Grow deliberately.",
    "Your week, finally legible",
    "Less chasing, more doing",
    "A home for the work between the work",
    "Clarity is a feature",
)
_FIRST_NAMES = (
    "Priya", "Marcus", "Elena", "Tom", "Aisha", "Jonas", "Mei", "Omar",
    "Sofia", "Liam", "Nadia", "Felix", "Ruth", "Kenji", "Alba", "Ravi",
    "Ingrid", "Diego", "Mara", "Sam", "Tessa", "Yusuf", "Clara", "Noah",
)
_LAST_NAMES = (
    "Sharma", "Okafor", "Novak", "Lindqvist", "Haddad", "Berg", "Tanaka",
    "Ali", "Rossi", "Murphy", "Khan", "Weber", "Osei", "Sato", "Moreau",
    "Iyer", "Haugen", "Vargas", "Kovac", "Reid", "Frost", "Nasser",
    "Lund", "Park",
)
_CITIES = (
    "Porto", "Gdansk", "Valparaiso", "Kochi", "Reykjavik", "Mombasa",
    "Tbilisi", "Hobart", "Cusco", "Aarhus", "Penang", "Lviv", "Tampere",
    "Oaxaca", "Bergen", "Windhoek", "Kotor", "Sapporo", "Galway", "Izmir",
)
_CATEGORIES = (
    "tools", "textiles", "ceramics", "stationery", "lighting", "storage",
    "garden", "kitchen", "audio", "prints", "bags", "timepieces",
)
_GENRES = (
    "history", "science", "poetry", "travel", "biography", "essays",
    "folklore", "design", "natural history", "memoir",
)
_CONDITIONS = ("clear", "overcast", "light rain", "breezy", "fog", "snow",
               "bright intervals", "heavy rain")
_STATUSES = ("backlog", "in progress", "in review", "blocked", "done")
_PRIORITIES = ("low", "normal", "high", "urgent")


def _generated_name(seed: Seed) -> str:
    stream = _stream(seed, "name")
    name = "%s %s" % (stream.choice(_ADJECTIVES), stream.choice(_NOUNS))
    if stream.chance(22):
        name += " " + stream.choice(("Collective", "Studio", "Works",
                                      "Society", "Lab", "Club"))
    return name


def _name(seed: Seed) -> str:
    trait = seed.traits.get("name")
    if isinstance(trait, str) and trait.strip():
        return trait.strip()
    return _generated_name(seed)


def _tagline(seed: Seed, stream_label: str) -> str:
    trait = seed.traits.get("tagline")
    if isinstance(trait, str) and trait.strip():
        return trait.strip()
    stream = _stream(seed, stream_label)
    return stream.choice(_TAGLINES).format(
        topic=stream.choice(_TOPICS), benefit=stream.choice(_BENEFITS)
    )


def _manifest(seed: Seed, name: str, hue: int, palette: dict,
              effective: dict, files: dict) -> dict:
    return {
        "format": 1,
        "species": seed.species,
        "name": name,
        "slug": _slug(name),
        "seed_fingerprint": seed.fingerprint(),
        "genome_hex": "%016x" % seed.genome,
        "generation": seed.generation,
        "parent": seed.parent,
        "hue": hue,
        "palette": palette,
        "effective_traits": effective,
        "traits": {k: seed.traits[k] for k in sorted(seed.traits)},
        "unknown_traits": {
            k: seed.traits[k]
            for k in sorted(seed.traits)
            if k not in _KNOWN_TRAITS
        },
        "files": sorted(files),
        "expanded_bytes": sum(
            len(c.encode("utf-8")) for c in files.values()
        ),
    }


def _readme(seed: Seed, name: str, tagline: str, files: dict,
            effective: dict, extra_lines) -> str:
    lines = [
        "# %s" % _md_line(name),
        "",
        _md_line(tagline),
        "",
        "Grown deterministically from a Seed Protocol seed "
        "(species `%s`, genome `%016x`). The same seed always grows "
        "these exact files; mutate the seed to explore variants."
        % (seed.species, seed.genome),
        "",
        "## Files",
        "",
    ]
    lines += ["- `%s`" % path for path in sorted(files)]
    lines += ["", "## Effective traits", ""]
    lines += [
        "- `%s`: %s" % (key, _md_line(effective[key]))
        for key in sorted(effective)
    ]
    if extra_lines:
        lines += [""] + list(extra_lines)
    lines += [
        "",
        "Generated content is procedural filler with bounded quality: "
        "a seed is compression by shared rules, not magic.",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Species: site
# ---------------------------------------------------------------------------

_SITE_MIDDLE_KINDS = (
    "features", "story", "stats", "process", "showcase", "testimonials",
    "pricing", "faq", "gallery", "principles",
)
_SITE_KICKERS = {
    "hero": "Welcome",
    "features": "What you get",
    "story": "Why we built it",
    "stats": "By the numbers",
    "process": "How it works",
    "showcase": "In the wild",
    "testimonials": "Kind words",
    "pricing": "Pricing",
    "faq": "Questions",
    "gallery": "Gallery",
    "principles": "Principles",
    "cta": "Get started",
}
_SITE_LAYOUTS = ("editorial", "split", "centered", "rail")


def _site_section(seed: Seed, index: int, kind: str, name: str,
                  tagline: str) -> dict:
    stream = _stream(seed, "site:section:%d:%s" % (index, kind))
    section = {
        "id": "%s-%d" % (kind, index + 1),
        "kind": kind,
        "kicker": _SITE_KICKERS[kind],
        "title": "",
        "body": "",
        "items": [],
    }
    topic = stream.choice(_TOPICS)
    benefit = stream.choice(_BENEFITS)
    if kind == "hero":
        section["title"] = stream.choice(_HEADLINES)
        section["body"] = tagline
        section["items"] = [
            {"title": "Start free", "text": "No card, no countdown timer."},
            {"title": "See a live example",
             "text": "Browse a grown workspace before you commit."},
        ]
    elif kind == "features":
        section["title"] = "Everything %s actually asked for" % topic
        section["body"] = (
            "We built the short list, polished it, and left the rest "
            "out. Each feature below earns its place every week."
        )
        for title, text in stream.shuffled(_FEATURES)[:stream.randint(3, 6)]:
            section["items"].append({"title": title, "text": text})
    elif kind == "story":
        section["title"] = "It started with a shared notebook"
        section["body"] = (
            "%s began when %s kept losing the thread across chats, "
            "spreadsheets, and sticky notes. The fix was not more "
            "software; it was one honest place to %s, with history "
            "nobody has to take on faith." % (name, topic, benefit)
        )
        section["items"] = [
            {"title": "Small on purpose",
             "text": "A short feature list we can keep excellent."},
            {"title": "Honest by default",
             "text": "Limits are stated where you can see them."},
        ]
    elif kind == "stats":
        section["title"] = "Quiet numbers, kept honestly"
        section["body"] = (
            "No vanity metrics. These are the figures we check each "
            "month, rounded down rather than up."
        )
        labels = stream.shuffled((
            "active groups", "entries kept tidy", "hours of admin saved",
            "exports taken home", "volunteers onboarded",
            "deadlines met early",
        ))[:4]
        for label in labels:
            section["items"].append({
                "title": "%s" % stream.randint(3, 940),
                "text": label,
            })
    elif kind == "process":
        section["title"] = "From seed to grown in an afternoon"
        section["body"] = (
            "Four steps, none of them a migration project. Most groups "
            "are inviting people before lunch."
        )
        for title, text in _STEPS[:stream.randint(3, 5)]:
            section["items"].append({"title": title, "text": text})
    elif kind == "showcase":
        section["title"] = "Grown by people like you"
        section["body"] = (
            "The same rules, very different gardens. A few recent "
            "examples from %s." % topic
        )
        for _ in range(stream.randint(3, 4)):
            example = "%s %s" % (stream.choice(_ADJECTIVES),
                                 stream.choice(_NOUNS))
            section["items"].append({
                "title": example,
                "text": "Uses %s to %s, with %d members and a weekly "
                        "digest everyone actually reads."
                        % (name, stream.choice(_BENEFITS),
                           stream.randint(4, 180)),
            })
    elif kind == "testimonials":
        section["title"] = "Kind words, unedited"
        section["body"] = "Collected with permission; spelling kept."
        for quote, author in stream.shuffled(_QUOTES)[:3]:
            section["items"].append({"title": author, "text": quote})
    elif kind == "pricing":
        section["title"] = "Flat, legible pricing"
        section["body"] = (
            "Start free. Upgrade when the group outgrows it, downgrade "
            "whenever. Prices in USD per workspace per month."
        )
        for plan, price, blurb, perks in _PLANS:
            section["items"].append({
                "title": plan,
                "text": blurb,
                "price": price,
                "perks": list(perks),
            })
    elif kind == "faq":
        section["title"] = "Questions, answered plainly"
        section["body"] = "Anything else, write to us; a person replies."
        for question, answer in stream.shuffled(_FAQS)[:stream.randint(3, 5)]:
            section["items"].append({"title": question, "text": answer})
    elif kind == "gallery":
        section["title"] = "A look around"
        section["body"] = (
            "Screenshots would go here in a hand-built site; a grown "
            "one paints honest colour studies instead."
        )
        for _ in range(stream.randint(4, 6)):
            section["items"].append({
                "title": "%s %s" % (stream.choice(_ADJECTIVES),
                                    stream.choice(_NOUNS)),
                "text": stream.choice((
                    "Morning light over the workspace",
                    "The weekly digest, mid-coffee",
                    "A tidy board at the end of term",
                    "New members finding their feet",
                    "The archive, exactly where it should be",
                )),
                "hue_shift": stream.choice((0, 24, 48, 120, 180, 240)),
            })
    elif kind == "principles":
        section["title"] = "What we will not do"
        section["body"] = (
            "Principles are only useful when they cost something. "
            "These have, and we kept them anyway."
        )
        for title, text in stream.shuffled((
            ("No dark patterns", "Cancelling is as easy as joining, "
             "in the same number of clicks."),
            ("No engagement bait", "We would rather you finished and "
             "closed the tab."),
            ("No data hostage-taking", "Exports are a feature, not a "
             "retention strategy."),
            ("No mystery pricing", "The price on this page is the "
             "price on the invoice."),
            ("No silent changes", "Release notes say what changed and "
             "why, in plain words."),
        ))[:4]:
            section["items"].append({"title": title, "text": text})
    elif kind == "cta":
        section["title"] = "Plant your first seed today"
        section["body"] = (
            "Free for small groups, ready in minutes, and yours to "
            "export whenever. %s" % tagline
        )
        section["items"] = [
            {"title": "Start free", "text": "Set up in an afternoon."},
            {"title": "Talk to us", "text": "A person replies within a day."},
        ]
    return section


def _site_section_html(section: dict, palette: dict) -> str:
    kind = section["kind"]
    lines = [
        '<section class="section section--%s" id="%s" data-reveal>'
        % (_esc(kind), _esc(section["id"])),
        '  <p class="kicker">%s</p>' % _esc(section["kicker"]),
    ]
    heading = "h1" if kind == "hero" else "h2"
    lines.append("  <%s>%s</%s>" % (heading, _esc(section["title"]), heading))
    lines.append('  <p class="lede">%s</p>' % _esc(section["body"]))
    items = section["items"]
    if kind == "hero" or kind == "cta":
        lines.append('  <div class="actions">')
        for i, item in enumerate(items):
            cls = "button" if i == 0 else "button button--ghost"
            lines.append(
                '    <a class="%s" href="#%s">%s</a>'
                % (cls, _esc(section["id"]), _esc(item["title"]))
            )
        lines.append("  </div>")
        lines.append('  <p class="fineprint">%s</p>'
                     % _esc(" ".join(i["text"] for i in items)))
    elif kind == "stats":
        lines.append('  <dl class="stats">')
        for item in items:
            lines.append(
                '    <div><dt data-count="%s">%s</dt><dd>%s</dd></div>'
                % (_esc(item["title"]), _esc(item["title"]),
                   _esc(item["text"]))
            )
        lines.append("  </dl>")
    elif kind == "testimonials":
        lines.append('  <div class="grid">')
        for item in items:
            lines.append(
                "    <blockquote><p>%s</p><cite>%s</cite></blockquote>"
                % (_esc(item["text"]), _esc(item["title"]))
            )
        lines.append("  </div>")
    elif kind == "faq":
        for item in items:
            lines.append(
                "  <details><summary>%s</summary><p>%s</p></details>"
                % (_esc(item["title"]), _esc(item["text"]))
            )
    elif kind == "pricing":
        lines.append('  <div class="grid">')
        for item in items:
            perks = "".join("<li>%s</li>" % _esc(p) for p in item["perks"])
            lines.append(
                '    <article class="card"><h3>%s</h3>'
                '<p class="price">$%d<span>/mo</span></p><p>%s</p>'
                "<ul>%s</ul></article>"
                % (_esc(item["title"]), item["price"],
                   _esc(item["text"]), perks)
            )
        lines.append("  </div>")
    elif kind == "gallery":
        lines.append('  <div class="grid gallery">')
        for item in items:
            colour = _hsl_hex(palette["hue"] + item["hue_shift"], 0.55, 0.62)
            lines.append(
                '    <figure><div class="swatch" style="background:%s" '
                'role="img" aria-label="%s"></div>'
                "<figcaption><strong>%s</strong> %s</figcaption></figure>"
                % (colour, _esc(item["text"]), _esc(item["title"]),
                   _esc(item["text"]))
            )
        lines.append("  </div>")
    elif kind == "process":
        lines.append('  <ol class="steps">')
        for item in items:
            lines.append(
                "    <li><h3>%s</h3><p>%s</p></li>"
                % (_esc(item["title"]), _esc(item["text"]))
            )
        lines.append("  </ol>")
    else:
        lines.append('  <div class="grid">')
        for item in items:
            lines.append(
                '    <article class="card"><h3>%s</h3><p>%s</p></article>'
                % (_esc(item["title"]), _esc(item["text"]))
            )
        lines.append("  </div>")
    lines.append("</section>")
    return "\n".join(lines)


def _site_css(palette: dict, layout: str) -> str:
    return """/* Grown by Seed Protocol. Layout: %(layout)s. Palette hue %(hue)d. */
:root {
  --primary: %(primary)s;
  --primary-dark: %(primary_dark)s;
  --accent: %(accent)s;
  --secondary: %(secondary)s;
  --background: %(background)s;
  --surface: %(surface)s;
  --ink: %(ink)s;
  --muted: %(muted)s;
  --line: %(line)s;
  --radius: 14px;
  --measure: 68rem;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--background);
  color: var(--ink);
  font: 16px/1.6 system-ui, -apple-system, "Segoe UI", sans-serif;
}
a { color: var(--primary-dark); }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
.site-header {
  position: sticky; top: 0; z-index: 10;
  display: flex; align-items: center; gap: 1rem;
  padding: 0.75rem 1.25rem;
  background: var(--surface); border-bottom: 1px solid var(--line);
}
.brand { font-weight: 700; font-size: 1.1rem; text-decoration: none; color: var(--ink); }
.brand::before {
  content: ""; display: inline-block; width: 0.7em; height: 0.7em;
  margin-right: 0.45em; border-radius: 50%%; background: var(--primary);
}
.nav-toggle { margin-left: auto; display: none; }
nav ul { display: flex; gap: 1rem; list-style: none; margin: 0; padding: 0; }
nav a { text-decoration: none; color: var(--muted); }
nav a:hover { color: var(--primary-dark); }
main { max-width: var(--measure); margin: 0 auto; padding: 0 1.25rem 4rem; }
.section { padding: 3.5rem 0 1rem; }
.kicker {
  text-transform: uppercase; letter-spacing: 0.12em; font-size: 0.78rem;
  font-weight: 700; color: var(--primary); margin: 0 0 0.5rem;
}
h1 { font-size: clamp(2.2rem, 6vw, 3.6rem); line-height: 1.05; margin: 0 0 1rem; }
h2 { font-size: clamp(1.6rem, 4vw, 2.3rem); line-height: 1.15; margin: 0 0 0.75rem; }
h3 { margin: 0 0 0.4rem; font-size: 1.05rem; }
.lede { font-size: 1.12rem; color: var(--muted); max-width: 42rem; margin: 0 0 1.5rem; }
.actions { display: flex; flex-wrap: wrap; gap: 0.75rem; }
.button {
  display: inline-block; padding: 0.7rem 1.3rem; border-radius: 999px;
  background: var(--primary); color: #fff; text-decoration: none; font-weight: 600;
}
.button:hover { background: var(--primary-dark); }
.button--ghost { background: transparent; color: var(--primary-dark); border: 1px solid var(--primary); }
.fineprint { color: var(--muted); font-size: 0.9rem; }
.grid { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr)); }
.card, blockquote, details {
  background: var(--surface); border: 1px solid var(--line);
  border-radius: var(--radius); padding: 1.1rem 1.2rem; margin: 0;
}
.card p, blockquote p { margin: 0; color: var(--muted); }
blockquote cite { display: block; margin-top: 0.7rem; font-style: normal; font-weight: 600; }
.stats { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); }
.stats div { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 1rem; }
.stats dt { font-size: 2rem; font-weight: 750; color: var(--primary-dark); font-variant-numeric: tabular-nums; }
.stats dd { margin: 0; color: var(--muted); }
.steps { counter-reset: step; list-style: none; padding: 0; display: grid; gap: 1rem; }
.steps li { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 1rem 1.2rem 1rem 3.6rem; position: relative; }
.steps li::before {
  counter-increment: step; content: counter(step);
  position: absolute; left: 1rem; top: 1rem; width: 1.8rem; height: 1.8rem;
  border-radius: 50%%; background: var(--accent); color: #fff;
  display: grid; place-items: center; font-weight: 700;
}
.price { font-size: 2rem; font-weight: 750; color: var(--ink) !important; }
.price span { font-size: 0.95rem; color: var(--muted); font-weight: 500; }
.card ul { margin: 0.8rem 0 0; padding-left: 1.1rem; color: var(--muted); }
details { margin-bottom: 0.7rem; }
summary { cursor: pointer; font-weight: 600; }
.gallery figure { margin: 0; }
.swatch { height: 9rem; border-radius: var(--radius); border: 1px solid var(--line); }
figcaption { color: var(--muted); padding-top: 0.5rem; }
footer { border-top: 1px solid var(--line); padding: 2rem 1.25rem; color: var(--muted); text-align: center; }
[data-reveal] { opacity: 1; }
.js [data-reveal] { opacity: 0; transform: translateY(12px); transition: opacity 0.5s ease, transform 0.5s ease; }
.js [data-reveal].is-visible { opacity: 1; transform: none; }
body[data-layout="centered"] .section { text-align: center; }
body[data-layout="centered"] .lede { margin-inline: auto; }
body[data-layout="centered"] .actions { justify-content: center; }
body[data-layout="editorial"] h1, body[data-layout="editorial"] h2 {
  font-family: Georgia, "Times New Roman", serif; font-weight: 600;
}
body[data-layout="split"] .section--hero .lede { max-width: 34rem; }
body[data-layout="rail"] main { border-left: 3px solid var(--line); }
@media (max-width: 40rem) {
  .nav-toggle { display: inline-block; }
  nav ul { display: none; flex-direction: column; }
  nav ul.is-open { display: flex; }
}
@media (prefers-reduced-motion: reduce) {
  .js [data-reveal] { opacity: 1; transform: none; transition: none; }
}
""" % dict(palette, layout=layout)


def _site_js(name: str) -> str:
    return """// Grown by Seed Protocol for %s. Progressive enhancement only:
// the page is fully readable with JavaScript disabled.
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  var toggle = document.querySelector(".nav-toggle");
  var navList = document.querySelector("nav ul");
  if (toggle && navList) {
    toggle.addEventListener("click", function () {
      var open = navList.classList.toggle("is-open");
      toggle.setAttribute("aria-expanded", String(open));
    });
  }

  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var sections = document.querySelectorAll("[data-reveal]");
  if (reduced || !("IntersectionObserver" in window)) {
    sections.forEach(function (el) { el.classList.add("is-visible"); });
  } else {
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12 });
    sections.forEach(function (el) { observer.observe(el); });
  }

  // Animate stat counters once, unless reduced motion is preferred.
  document.querySelectorAll("[data-count]").forEach(function (el) {
    var target = parseInt(el.getAttribute("data-count"), 10);
    if (reduced || isNaN(target)) { return; }
    var start = null;
    function frame(now) {
      if (start === null) { start = now; }
      var progress = Math.min((now - start) / 900, 1);
      el.textContent = String(Math.round(target * progress));
      if (progress < 1) { requestAnimationFrame(frame); }
    }
    requestAnimationFrame(frame);
  });
})();
""" % json.dumps(name, ensure_ascii=False)


def _grow_site(seed: Seed) -> Growth:
    name = _name(seed)
    tagline = _tagline(seed, "site:tagline")
    hue = _hue(seed)
    palette = _palette(hue)
    layout = _stream(seed, "site:layout").choice(_SITE_LAYOUTS)
    default_sections = _stream(seed, "site:section-count").randint(5, 8)
    count = _count_trait(seed, "sections", default_sections)

    kinds = ["hero"]
    if count >= 2:
        middle = _stream(seed, "site:section-order").shuffled(
            _SITE_MIDDLE_KINDS
        )
        kinds += middle[: count - 2] if count >= 3 else middle[:1]
    if count >= 3:
        kinds.append("cta")
    sections = [
        _site_section(seed, i, kind, name, tagline)
        for i, kind in enumerate(kinds)
    ]

    nav_items = "\n".join(
        '        <li><a href="#%s">%s</a></li>'
        % (_esc(s["id"]), _esc(s["kicker"]))
        for s in sections[1:]
    )
    body_sections = "\n".join(
        _site_section_html(s, palette) for s in sections
    )
    index_html = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<meta name="description" content="%s">
<link rel="stylesheet" href="styles.css">
</head>
<body data-layout="%s">
<header class="site-header">
  <a class="brand" href="#%s">%s</a>
  <button class="nav-toggle" type="button" aria-expanded="false" aria-label="Toggle navigation">Menu</button>
  <nav aria-label="Sections">
    <ul>
%s
    </ul>
  </nav>
</header>
<main>
%s
</main>
<footer>
  <p>%s -- grown from a seed. Same seed, same site, every time.</p>
</footer>
<script src="app.js" defer></script>
</body>
</html>
""" % (
        _esc(name), _esc(tagline), _esc(layout), _esc(sections[0]["id"]),
        _esc(name), nav_items, body_sections, _esc(name),
    )

    data = {
        "name": name,
        "slug": _slug(name),
        "tagline": tagline,
        "species": "site",
        "layout": layout,
        "palette": palette,
        "navigation": [
            {"id": s["id"], "label": s["kicker"]} for s in sections
        ],
        "sections": sections,
    }
    effective = {
        "name": name, "hue": hue, "sections": count, "layout": layout,
    }
    files = {
        "index.html": index_html,
        "styles.css": _site_css(palette, layout),
        "app.js": _site_js(name),
        "data.json": _json_text(data),
    }
    files["README.md"] = _readme(
        seed, name, tagline, dict(files, **{"README.md": ""}), effective,
        ["Open `index.html` in a browser; no build step or network "
         "access is needed."],
    )
    manifest = _manifest(seed, name, hue, palette, effective, files)
    return Growth(seed.fingerprint(), "site", name, files, manifest)


# ---------------------------------------------------------------------------
# Species: app
# ---------------------------------------------------------------------------

_APP_MIDDLE_KINDS = (
    "dashboard", "list", "detail", "search", "form", "profile",
    "calendar", "messages", "insights", "library", "checkout",
    "onboarding", "notifications", "map", "editor", "activity",
    "collections", "planner", "wallet", "support", "achievements",
    "discover",
)
_APP_KIND_TITLES = {
    "home": "Home", "dashboard": "Dashboard", "list": "Browse",
    "detail": "Details", "search": "Search", "form": "New entry",
    "profile": "Profile", "calendar": "Calendar", "messages": "Messages",
    "insights": "Insights", "library": "Library", "checkout": "Checkout",
    "onboarding": "Welcome", "notifications": "Notifications",
    "map": "Map", "editor": "Editor", "activity": "Activity",
    "collections": "Collections", "planner": "Planner", "wallet": "Wallet",
    "support": "Support", "achievements": "Achievements",
    "discover": "Discover", "settings": "Settings",
}
_APP_COMPONENTS = {
    "home": ("greeting_header", "summary_card", "quick_actions",
             "recent_list", "progress_ring"),
    "dashboard": ("stat_tiles", "trend_chart", "alert_banner",
                  "task_list", "activity_feed"),
    "list": ("search_field", "filter_chips", "item_rows", "sort_menu",
             "empty_state"),
    "detail": ("hero_media", "title_block", "attribute_table",
               "action_bar", "related_items"),
    "search": ("search_field", "recent_searches", "suggestion_rows",
               "result_list", "empty_state"),
    "form": ("text_field", "date_picker", "toggle_row", "photo_picker",
             "submit_button", "validation_summary"),
    "profile": ("avatar_header", "stat_row", "menu_list", "badge_shelf",
                "sign_out_button"),
    "calendar": ("month_grid", "agenda_list", "event_chips",
                 "add_event_button"),
    "messages": ("conversation_list", "unread_badges", "message_thread",
                 "composer"),
    "insights": ("trend_chart", "comparison_bars", "insight_cards",
                 "export_button"),
    "library": ("shelf_grid", "filter_chips", "item_rows",
                "reading_progress"),
    "checkout": ("order_summary", "address_form", "payment_picker",
                 "total_row", "place_order_button"),
    "onboarding": ("welcome_panel", "step_indicator", "choice_cards",
                   "continue_button", "skip_link"),
    "notifications": ("notification_rows", "group_headers",
                      "mark_all_read", "empty_state"),
    "map": ("map_canvas", "place_pins", "bottom_sheet", "locate_button"),
    "editor": ("title_field", "rich_text_area", "toolbar",
               "attachment_row", "save_button"),
    "activity": ("activity_feed", "streak_card", "milestone_list"),
    "collections": ("collection_grid", "cover_tiles", "new_collection",
                    "item_count_badges"),
    "planner": ("week_strip", "plan_blocks", "reminder_toggles",
                "add_block_button"),
    "wallet": ("balance_card", "transaction_rows", "spending_chart",
               "add_funds_button"),
    "support": ("help_topics", "faq_accordion", "contact_button",
                "status_banner"),
    "achievements": ("badge_shelf", "progress_bars", "next_milestone"),
    "discover": ("featured_carousel", "category_chips", "item_rows",
                 "trending_list"),
    "settings": ("toggle_row", "picker_row", "account_section",
                 "about_section", "sign_out_button"),
}
_APP_EMPTY_STATES = (
    "Nothing here yet. Add your first entry to get started.",
    "All clear. New items will appear here as they arrive.",
    "No results match that search. Try fewer words.",
    "This space is empty for now -- that can be a good thing.",
)
_APP_ACTIONS = (
    "create", "edit", "share", "archive", "export", "refresh",
    "filter", "sort", "invite", "save_draft",
)


def _app_screen(seed: Seed, index: int, kind: str, name: str) -> dict:
    stream = _stream(seed, "app:screen:%d:%s" % (index, kind))
    title = _APP_KIND_TITLES[kind]
    pool = list(_APP_COMPONENTS[kind])
    count = stream.randint(min(3, len(pool)), len(pool))
    chosen = pool[:count] if stream.chance(50) else stream.shuffled(pool)[:count]
    components = []
    for component in chosen:
        entry = {
            "type": component,
            "id": "%s-%s" % (kind, component.replace("_", "-")),
        }
        if component in ("item_rows", "recent_list", "task_list",
                         "activity_feed", "conversation_list",
                         "transaction_rows", "notification_rows",
                         "result_list", "suggestion_rows"):
            entry["rows"] = stream.randint(3, 9)
            entry["sample_titles"] = [
                "%s %s" % (stream.choice(_ADJECTIVES), stream.choice(_NOUNS))
                for _ in range(3)
            ]
        elif component in ("stat_tiles", "stat_row", "summary_card"):
            entry["stats"] = [
                {
                    "label": stream.choice((
                        "active", "completed", "waiting", "shared",
                        "this week", "streak days",
                    )),
                    "value": stream.randint(0, 480),
                }
                for _ in range(stream.randint(2, 4))
            ]
        elif component in ("toggle_row", "reminder_toggles"):
            entry["label"] = stream.choice((
                "Weekly digest", "Deadline reminders", "Quiet hours",
                "Share activity", "Offline downloads",
            ))
            entry["default_on"] = stream.chance(60)
        elif component in ("search_field", "text_field", "title_field"):
            entry["placeholder"] = stream.choice((
                "Search by name or place", "Give it a clear title",
                "What are you looking for?",
            ))
        elif component == "empty_state":
            entry["message"] = stream.choice(_APP_EMPTY_STATES)
        elif component.endswith("_button") or component in (
            "quick_actions", "action_bar", "continue_button",
        ):
            entry["label"] = stream.choice((
                "Continue", "Save", "Add new", "Share", "Done",
                "Get started",
            ))
        components.append(entry)
    return {
        "id": "%s-%d" % (kind, index + 1),
        "kind": kind,
        "title": title,
        "route": "/%s" % kind,
        "tab": index < 5,
        "purpose": "The %s screen of %s: helps %s %s."
                   % (title.lower(), name, stream.choice(_TOPICS),
                      stream.choice(_BENEFITS)),
        "components": components,
        "actions": stream.shuffled(_APP_ACTIONS)[:stream.randint(2, 4)],
        "empty_state": stream.choice(_APP_EMPTY_STATES),
        "loading_state": "Skeleton rows with a status line in words, "
                         "never a blank screen.",
        "error_state": "Plain-language message with a retry button and "
                       "the last good data kept visible.",
    }


def _app_theme_css(palette: dict) -> str:
    return """/* Grown by Seed Protocol. Palette hue %(hue)d. */
:root {
  --primary: %(primary)s;
  --primary-dark: %(primary_dark)s;
  --accent: %(accent)s;
  --secondary: %(secondary)s;
  --background: %(background)s;
  --surface: %(surface)s;
  --ink: %(ink)s;
  --muted: %(muted)s;
  --line: %(line)s;
  --radius: 16px;
  --tap-target: 48px;
  --space: 16px;
}
.screen { background: var(--background); color: var(--ink);
  font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
  padding: var(--space); }
.card { background: var(--surface); border: 1px solid var(--line);
  border-radius: var(--radius); padding: var(--space); }
.button-primary { background: var(--primary); color: #fff; border: 0;
  border-radius: 999px; min-height: var(--tap-target);
  padding: 0 1.4rem; font-weight: 600; }
.button-primary:active { background: var(--primary-dark); }
.tab-bar { display: flex; border-top: 1px solid var(--line);
  background: var(--surface); }
.tab-bar a { flex: 1; text-align: center; padding: 0.7rem 0;
  color: var(--muted); text-decoration: none; min-height: var(--tap-target); }
.tab-bar a[aria-current="page"] { color: var(--primary-dark); font-weight: 700; }
.chip { border: 1px solid var(--line); border-radius: 999px;
  padding: 0.3rem 0.8rem; color: var(--muted); background: var(--surface); }
.chip[aria-pressed="true"] { background: var(--primary); color: #fff;
  border-color: var(--primary); }
.stat-value { font-size: 1.8rem; font-weight: 750;
  font-variant-numeric: tabular-nums; color: var(--primary-dark); }
.status { color: var(--muted); }
@media (prefers-reduced-motion: reduce) {
  * { animation: none !important; transition: none !important; }
}
""" % palette


def _grow_app(seed: Seed) -> Growth:
    name = _name(seed)
    tagline = _tagline(seed, "app:tagline")
    hue = _hue(seed)
    palette = _palette(hue)
    default_screens = _stream(seed, "app:screen-count").randint(6, 10)
    count = _count_trait(seed, "screens", default_screens)

    kinds = ["home"]
    if count >= 2:
        middle = _stream(seed, "app:screen-order").shuffled(
            _APP_MIDDLE_KINDS
        )
        if count >= 4:
            kinds += middle[: count - 2]
            kinds.append("settings")
        else:
            kinds += middle[: count - 1]
    screens = [
        _app_screen(seed, i, kind, name) for i, kind in enumerate(kinds)
    ]
    feature_stream = _stream(seed, "app:features")
    features = [
        {"title": title, "text": text}
        for title, text in feature_stream.shuffled(_FEATURES)[:6]
    ]
    app = {
        "name": name,
        "slug": _slug(name),
        "tagline": tagline,
        "species": "app",
        "version": "1.0.0",
        "platforms": ["ios", "android", "web"],
        "palette": palette,
        "navigation": {
            "style": "tab-bar",
            "tabs": [
                {"id": s["id"], "title": s["title"], "route": s["route"]}
                for s in screens if s["tab"]
            ],
        },
        "features": features,
        "settings_defaults": {
            "weekly_digest": True,
            "deadline_reminders": True,
            "quiet_hours": "22:00-07:00",
            "offline_first": True,
            "analytics_opt_in": False,
        },
        "accessibility": {
            "min_tap_target_px": 48,
            "status_in_words": True,
            "reduced_motion": "respected",
            "dynamic_type": "supported",
        },
        "screen_count": count,
    }
    effective = {"name": name, "hue": hue, "screens": count}
    files = {
        "app.json": _json_text(app),
        "screens.json": _json_text({"name": name, "screens": screens}),
        "theme.css": _app_theme_css(palette),
    }
    files["README.md"] = _readme(
        seed, name, tagline, dict(files, **{"README.md": ""}), effective,
        [
            "This is an app skeleton: `app.json` describes the product,",
            "`screens.json` lists %d screens with their components, "
            "states, and actions," % count,
            "and `theme.css` carries the palette as CSS variables.",
            "Feed the JSON to your framework of choice to build it.",
        ],
    )
    manifest = _manifest(seed, name, hue, palette, effective, files)
    return Growth(seed.fingerprint(), "app", name, files, manifest)


# ---------------------------------------------------------------------------
# Species: data
# ---------------------------------------------------------------------------

# Each domain: (id prefix, fields).  A field is
# (name, json_type, generator_kind, description, extra_schema).
_DATA_DOMAINS = {
    "products": ("prd", (
        ("sku", "string", "code", "Stock-keeping code", {}),
        ("name", "string", "product_name", "Product name", {}),
        ("category", "string", "category", "Product category",
         {"enum": list(_CATEGORIES)}),
        ("price", "number", "price", "Price in USD",
         {"minimum": 1, "maximum": 999}),
        ("stock", "integer", "stock", "Units in stock",
         {"minimum": 0, "maximum": 500}),
        ("rating", "number", "rating", "Mean customer rating, 1-5",
         {"minimum": 1, "maximum": 5}),
        ("in_stock", "boolean", "in_stock", "Whether stock is above zero",
         {}),
        ("launched_on", "string", "date", "Launch date",
         {"format": "date"}),
    )),
    "books": ("bok", (
        ("catalog_code", "string", "code", "Catalogue code", {}),
        ("title", "string", "book_title", "Book title", {}),
        ("author", "string", "person", "Author name", {}),
        ("genre", "string", "genre", "Genre", {"enum": list(_GENRES)}),
        ("pages", "integer", "pages", "Page count",
         {"minimum": 48, "maximum": 1200}),
        ("published_year", "integer", "year", "Publication year",
         {"minimum": 1950, "maximum": 2026}),
        ("rating", "number", "rating", "Mean reader rating, 1-5",
         {"minimum": 1, "maximum": 5}),
        ("available", "boolean", "bool", "On the shelf right now", {}),
    )),
    "places": ("plc", (
        ("name", "string", "place_name", "Place name", {}),
        ("city", "string", "city", "Nearest city", {}),
        ("latitude", "number", "latitude", "Latitude in degrees",
         {"minimum": -60, "maximum": 75}),
        ("longitude", "number", "longitude", "Longitude in degrees",
         {"minimum": -180, "maximum": 180}),
        ("rating", "number", "rating", "Mean visitor rating, 1-5",
         {"minimum": 1, "maximum": 5}),
        ("visitors_per_year", "integer", "visitors",
         "Approximate yearly visitors",
         {"minimum": 100, "maximum": 900000}),
        ("open_to_public", "boolean", "bool", "Open to the public", {}),
    )),
    "observations": ("obs", (
        ("station", "string", "code", "Weather station code", {}),
        ("city", "string", "city", "Station city", {}),
        ("observed_on", "string", "date", "Observation date",
         {"format": "date"}),
        ("temperature_c", "number", "temperature",
         "Temperature in Celsius", {"minimum": -25, "maximum": 42}),
        ("humidity_percent", "integer", "humidity", "Relative humidity",
         {"minimum": 5, "maximum": 100}),
        ("pressure_hpa", "integer", "pressure", "Sea-level pressure",
         {"minimum": 960, "maximum": 1055}),
        ("condition", "string", "condition", "Sky condition",
         {"enum": list(_CONDITIONS)}),
    )),
    "events": ("evt", (
        ("title", "string", "event_title", "Event title", {}),
        ("venue", "string", "place_name", "Venue name", {}),
        ("city", "string", "city", "Host city", {}),
        ("starts_on", "string", "date", "Start date", {"format": "date"}),
        ("capacity", "integer", "capacity", "Seat capacity",
         {"minimum": 20, "maximum": 5000}),
        ("registered", "integer", "registered", "Registrations so far",
         {"minimum": 0, "maximum": 5000}),
        ("ticket_price", "number", "price", "Ticket price in USD",
         {"minimum": 1, "maximum": 999}),
        ("sold_out", "boolean", "sold_out", "Whether capacity is full",
         {}),
    )),
    "projects": ("prj", (
        ("title", "string", "project_title", "Project title", {}),
        ("owner", "string", "person", "Project owner", {}),
        ("status", "string", "status", "Workflow status",
         {"enum": list(_STATUSES)}),
        ("priority", "string", "priority", "Priority",
         {"enum": list(_PRIORITIES)}),
        ("estimate_hours", "integer", "estimate", "Estimated hours",
         {"minimum": 1, "maximum": 400}),
        ("progress_percent", "integer", "progress", "Completion percent",
         {"minimum": 0, "maximum": 100}),
        ("due_on", "string", "date", "Due date", {"format": "date"}),
        ("archived", "boolean", "bool", "Archived projects are read-only",
         {}),
    )),
}
_DATA_DOMAIN_NAMES = tuple(sorted(_DATA_DOMAINS))
_EPOCH = date(2024, 1, 1)


def _data_value(stream: _Stream, kind: str, index: int, record: dict):
    if kind == "code":
        letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
        return "%s%s-%04d" % (
            letters[stream.below(len(letters))],
            letters[stream.below(len(letters))],
            stream.randint(100, 9999),
        )
    if kind == "product_name":
        return "%s %s %s" % (
            stream.choice(_ADJECTIVES), stream.choice(_NOUNS),
            stream.choice(("Kit", "Set", "Edition", "Mini", "Pro", "No. 2")),
        )
    if kind == "book_title":
        return stream.choice((
            "The %s %s", "%s of the %s", "A %s %s", "Notes on the %s %s",
        )) % (stream.choice(_ADJECTIVES), stream.choice(_NOUNS))
    if kind == "place_name":
        return "%s %s" % (
            stream.choice(_ADJECTIVES),
            stream.choice(("Hall", "Gardens", "Museum", "Market",
                           "Observatory", "Library", "Pavilion", "Depot")),
        )
    if kind == "event_title":
        return "%s %s %s" % (
            stream.choice(_ADJECTIVES), stream.choice(_NOUNS),
            stream.choice(("Festival", "Meetup", "Workshop", "Fair",
                           "Symposium", "Market Day")),
        )
    if kind == "project_title":
        return "%s %s" % (
            stream.choice(("Rebuild", "Launch", "Audit", "Migrate",
                           "Document", "Prototype", "Refresh", "Automate")),
            stream.choice(("the archive", "onboarding", "the digest",
                           "search", "exports", "the dashboard",
                           "notifications", "the catalogue")),
        )
    if kind == "person":
        return "%s %s" % (stream.choice(_FIRST_NAMES),
                          stream.choice(_LAST_NAMES))
    if kind == "city":
        return stream.choice(_CITIES)
    if kind == "category":
        return stream.choice(_CATEGORIES)
    if kind == "genre":
        return stream.choice(_GENRES)
    if kind == "condition":
        return stream.choice(_CONDITIONS)
    if kind == "status":
        return stream.choice(_STATUSES)
    if kind == "priority":
        return stream.choice(_PRIORITIES)
    if kind == "price":
        return stream.randint(100, 99900) / 100.0
    if kind == "rating":
        return stream.randint(10, 50) / 10.0
    if kind == "temperature":
        return stream.randint(-250, 420) / 10.0
    if kind == "latitude":
        return stream.randint(-60000, 75000) / 1000.0
    if kind == "longitude":
        return stream.randint(-180000, 180000) / 1000.0
    if kind == "stock":
        return stream.randint(0, 500)
    if kind == "in_stock":
        return record.get("stock", 0) > 0
    if kind == "pages":
        return stream.randint(48, 1200)
    if kind == "year":
        return stream.randint(1950, 2026)
    if kind == "visitors":
        return stream.randint(1, 9000) * 100
    if kind == "humidity":
        return stream.randint(5, 100)
    if kind == "pressure":
        return stream.randint(960, 1055)
    if kind == "capacity":
        return stream.randint(2, 500) * 10
    if kind == "registered":
        capacity = record.get("capacity", 100)
        return stream.randint(0, capacity)
    if kind == "sold_out":
        return record.get("registered", 0) >= record.get("capacity", 1)
    if kind == "estimate":
        return stream.randint(1, 400)
    if kind == "progress":
        if record.get("status") == "done":
            return 100
        if record.get("status") == "backlog":
            return 0
        return stream.randint(1, 99)
    if kind == "date":
        return (_EPOCH + timedelta(days=stream.randint(0, 1095))).isoformat()
    if kind == "bool":
        return stream.chance(65)
    raise ValueError("unknown data generator kind %r" % kind)


def _grow_data(seed: Seed) -> Growth:
    name = _name(seed)
    tagline = _tagline(seed, "data:tagline")
    hue = _hue(seed)
    palette = _palette(hue)
    domain = _stream(seed, "data:domain").choice(_DATA_DOMAIN_NAMES)
    prefix, fields = _DATA_DOMAINS[domain]
    default_records = _stream(seed, "data:record-count").randint(24, 120)
    count = _count_trait(seed, "records", default_records)

    records = []
    for i in range(count):
        # Per-record stream: record i is identical whatever the total.
        stream = _stream(seed, "data:record:%s:%d" % (domain, i))
        record = {"id": "%s-%04d" % (prefix, i + 1)}
        for field_name, _type, kind, _desc, _extra in fields:
            record[field_name] = _data_value(stream, kind, i, record)
        records.append(record)

    properties = {
        "id": {"type": "string", "description": "Stable record id",
               "pattern": "^%s-[0-9]{4,}$" % prefix},
    }
    field_list = [{
        "name": "id", "type": "string",
        "description": "Stable record id",
    }]
    for field_name, json_type, _kind, description, extra in fields:
        schema = {"type": json_type, "description": description}
        schema.update(extra)
        properties[field_name] = schema
        field_list.append({
            "name": field_name, "type": json_type,
            "description": description,
        })
    schema_doc = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "%s (%s)" % (name, domain),
        "description": tagline,
        "type": "object",
        "required": ["name", "domain", "record_count", "records"],
        "properties": {
            "name": {"type": "string"},
            "domain": {"type": "string", "enum": [domain]},
            "record_count": {"type": "integer", "minimum": 1},
            "records": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": sorted(properties),
                    "properties": properties,
                    "additionalProperties": False,
                },
            },
        },
        "fields": field_list,
    }
    dataset = {
        "name": name,
        "slug": _slug(name),
        "tagline": tagline,
        "species": "data",
        "domain": domain,
        "record_count": count,
        "records": records,
    }
    effective = {
        "name": name, "hue": hue, "records": count, "domain": domain,
    }
    files = {
        "dataset.json": _json_text(dataset),
        "schema.json": _json_text(schema_doc),
    }
    table = ["| Field | Type | Description |", "|---|---|---|"]
    table += [
        "| `%s` | %s | %s |" % (f["name"], f["type"], f["description"])
        for f in field_list
    ]
    files["README.md"] = _readme(
        seed, name, tagline, dict(files, **{"README.md": ""}), effective,
        [
            "A %s dataset with %d records. `dataset.json` holds the "
            "records; `schema.json` describes every field." % (domain, count),
            "",
        ] + table,
    )
    manifest = _manifest(seed, name, hue, palette, effective, files)
    return Growth(seed.fingerprint(), "data", name, files, manifest)


# ---------------------------------------------------------------------------
# grow / mutate / diff
# ---------------------------------------------------------------------------

def grow(seed: Seed) -> Growth:
    """Expand a seed deterministically into files.

    Growth depends only on genome, species, and traits -- generation
    and parent are lineage, recorded in the manifest but not grown
    from -- so a rate-0 mutant grows byte-identical files.
    """
    if not isinstance(seed, Seed):
        raise TypeError("grow() requires a Seed, got %s"
                        % type(seed).__name__)
    if seed.species == "site":
        return _grow_site(seed)
    if seed.species == "app":
        return _grow_app(seed)
    return _grow_data(seed)


def _mutate_string(value: str, draws) -> str:
    letters = "abcdefghijklmnopqrstuvwxyz"
    if not value:
        return letters[draws[0] % len(letters)]
    op = draws[0] % 4
    pos = draws[1] % len(value)
    if op == 0:  # substitute a character
        replacement = letters[draws[2] % len(letters)]
        if value[pos] == replacement:
            replacement = letters[(draws[2] + 1) % len(letters)]
        return value[:pos] + replacement + value[pos + 1:]
    if op == 1:  # insert a character
        return value[:pos] + letters[draws[2] % len(letters)] + value[pos:]
    if op == 2 and len(value) > 1:  # delete a character
        return value[:pos] + value[pos + 1:]
    suffix = ("-prime", " II", " Nova", "-beta", " Plus", " Mk2")[draws[2] % 6]
    return value + suffix


def mutate(seed: Seed, rate: float = 0.1, mutation_seed: int = 0) -> Seed:
    """Return a deterministic mutant of ``seed``.

    Each genome bit flips independently with probability ``rate``
    (draws are thresholded, so a higher rate flips a superset of the
    bits a lower rate flips, for the same mutation seed).  Trait
    values are perturbed with the same probability.  Rate 0 leaves
    genome and traits unchanged.  The result's generation is one
    higher and its parent is the original fingerprint.
    """
    if not isinstance(seed, Seed):
        raise TypeError("mutate() requires a Seed, got %s"
                        % type(seed).__name__)
    if isinstance(rate, bool) or not isinstance(rate, (int, float)):
        raise ValueError("rate must be a number in [0, 1]")
    if not math.isfinite(rate) or not 0.0 <= rate <= 1.0:
        raise ValueError("rate must be in [0, 1], got %r" % (rate,))
    if not _is_int(mutation_seed):
        raise ValueError("mutation_seed must be an int")

    base = seed.genome ^ int.from_bytes(
        hashlib.sha256(seed.fingerprint().encode("ascii")).digest()[:8],
        "little",
    )
    stream = _Stream(base, "mutate:%d" % mutation_seed)

    genome = seed.genome
    for bit in range(64):
        if stream.uniform() < rate:
            genome ^= 1 << bit

    traits = {}
    for key in sorted(seed.traits):
        value = seed.traits[key]
        # Fixed draw pattern per trait, whatever the rate or type, so
        # thresholds stay monotonic and order-independent.
        decision = stream.uniform()
        draws = [stream.u64() for _ in range(4)]
        if decision >= rate:
            traits[key] = value
            continue
        if isinstance(value, bool):
            traits[key] = not value
        elif isinstance(value, int):
            span = max(1, abs(value) // 4)
            delta = 1 + draws[0] % span
            if draws[1] % 2:
                delta = -delta
            new_value = value + delta
            if key in _TRAIT_BOUNDS:
                lo, hi = _TRAIT_BOUNDS[key]
                new_value = _clamp(new_value, lo, hi)
                if new_value == value:  # clamped at the bound; step inward
                    new_value = value - 1 if value >= hi else value + 1
            traits[key] = new_value
        elif isinstance(value, float):
            factor = 0.8 + (draws[0] % 1000) / 1000.0 * 0.45
            if draws[1] % 2:
                factor = 1.0 / factor
            new_value = round(value * factor, 6)
            if new_value == value:
                new_value = round(value + 0.1, 6)
            if key in _TRAIT_BOUNDS:
                lo, hi = _TRAIT_BOUNDS[key]
                new_value = float(_clamp(int(round(new_value)), lo, hi))
            traits[key] = new_value
        else:  # str
            traits[key] = _mutate_string(value, draws)

    return Seed(
        genome=genome,
        species=seed.species,
        traits=traits,
        generation=seed.generation + 1,
        parent=seed.fingerprint(),
        version=seed.version,
    )


def _same_trait_value(a, b) -> bool:
    """Type-sensitive equality (1, 1.0, and True are distinct traits)."""
    return type(a) is type(b) and a == b


def diff_seeds(a: Seed, b: Seed) -> dict:
    """Measure how far apart two seeds are.

    ``similarity`` is 1.0 iff genome, species, and traits are
    identical (generation and parent are lineage, not identity);
    otherwise it is a weighted blend of genome, species, and trait
    agreement, always strictly below 1.0.
    """
    for seed in (a, b):
        if not isinstance(seed, Seed):
            raise TypeError("diff_seeds() requires Seeds, got %s"
                            % type(seed).__name__)
    hamming = bin(a.genome ^ b.genome).count("1")
    trait_changes = {}
    keys = sorted(set(a.traits) | set(b.traits))
    matching = 0
    for key in keys:
        in_a, in_b = key in a.traits, key in b.traits
        if in_a and in_b and _same_trait_value(a.traits[key], b.traits[key]):
            matching += 1
        else:
            trait_changes[key] = [
                a.traits[key] if in_a else None,
                b.traits[key] if in_b else None,
            ]
    identical = (
        hamming == 0
        and a.species == b.species
        and not trait_changes
    )
    if identical:
        similarity = 1.0
    else:
        genome_sim = 1.0 - hamming / 64.0
        species_sim = 1.0 if a.species == b.species else 0.0
        trait_sim = matching / len(keys) if keys else 1.0
        similarity = 0.6 * genome_sim + 0.15 * species_sim + 0.25 * trait_sim
        similarity = min(max(similarity, 0.0), 0.999999)
    return {
        "genome_hamming": hamming,
        "species_changed": a.species != b.species,
        "generation_delta": b.generation - a.generation,
        "trait_changes": trait_changes,
        "similarity": similarity,
    }
