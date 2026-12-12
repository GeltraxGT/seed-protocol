"use strict";
/* Seed Protocol demo growth engine.
   In-browser simulation mirroring the concept; NOT byte-identical to the
   Python core. Deterministic: SplitMix64 over BigInt, seeded from the
   64-bit genome plus a per-stream label hash. Same genome + traits =
   same grown preview, every time. Zero external resources. */

const MASK64 = (1n << 64n) - 1n;
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function labelHash(label) {
  // FNV-1a 64 over the stream label, so each stream is independent.
  let h = 0xcbf29ce484222325n;
  for (let i = 0; i < label.length; i++) {
    h ^= BigInt(label.charCodeAt(i));
    h = (h * 0x100000001b3n) & MASK64;
  }
  return h;
}

function splitMix64(genome, label) {
  let state = (genome ^ labelHash(label)) & MASK64;
  return function next() {
    state = (state + 0x9e3779b97f4a7c15n) & MASK64;
    let z = state;
    z = ((z ^ (z >> 30n)) * 0xbf58476d1ce4e5b9n) & MASK64;
    z = ((z ^ (z >> 27n)) * 0x94d049bb133111ebn) & MASK64;
    return (z ^ (z >> 31n)) & MASK64;
  };
}

function rng(genome, label) {
  const next = splitMix64(genome, label);
  return {
    int(n) { return Number(next() % BigInt(n)); },
    range(lo, hi) { return lo + this.int(hi - lo + 1); },
    pick(arr) { return arr[this.int(arr.length)]; },
    chance(pct) { return this.int(100) < pct; },
  };
}

const NAME_A = ["Amber", "Quiet", "North", "Velvet", "Copper", "Willow", "Harbour",
  "Meadow", "Summit", "Lantern", "Ember", "Juniper", "Marble", "Saffron", "Tidal", "Fern"];
const NAME_B = ["Atlas", "Studio", "Works", "Journal", "Collective", "Press",
  "Garden", "Exchange", "Observatory", "Bakery", "Signal", "Archive", "Kitchen", "Voyage"];
const TAGLINES = [
  "Grown from a single seed, tended by rules.",
  "Small beginnings, carefully expanded.",
  "Everything here unfolded from 64 bits.",
  "Deterministic by design, surprising by mutation.",
  "Plant once. Harvest a whole product.",
  "The same seed always grows the same place.",
];
const SECTION_TITLES = ["Our story", "What we make", "How it works", "Field notes",
  "The collection", "People and craft", "Numbers that matter", "Visit us",
  "Questions, answered", "From the journal", "Seasonal highlights", "Start here"];
const SENTENCES = [
  "Each part of this page was chosen by a deterministic stream seeded from the genome.",
  "No server decided this layout; the growth rules and the seed did.",
  "Mutate one bit and neighbouring sections rearrange, rename and recolour.",
  "Procedural filler, honestly labelled: the structure is real, the copy is a stand-in.",
  "A seed is compression by shared rules — the rules are the bulk of the system.",
  "Regrow this exact genome anywhere and this exact section returns.",
  "Traits steer growth without breaking determinism: sections and hue are honoured first.",
  "Lineage is recorded, so every variant knows which seed it came from.",
];
const NAV = ["Home", "Story", "Work", "Notes", "Visit", "Contact", "Journal", "About"];
const METRICS = ["seeds planted", "variants grown", "sections unfurled", "bytes expanded",
  "generations kept", "rules shared", "sites harvested", "mutations tried"];
const RECORD_KINDS = ["specimen", "batch", "plot", "harvest", "variant", "survey"];

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function growSimulation(seed) {
  const { genome, species, traits } = seed;
  const nameR = rng(genome, "name");
  const name = traits.name || (nameR.pick(NAME_A) + " " + nameR.pick(NAME_B));
  const hue = (typeof traits.hue === "number")
    ? ((traits.hue % 360) + 360) % 360
    : Number(genome % 360n);
  const count = Math.max(1, Math.min(12, traits.sections || 5));
  const palette = {
    hue,
    deep: `hsl(${hue} 45% 26%)`,
    mid: `hsl(${hue} 48% 38%)`,
    soft: `hsl(${hue} 60% 92%)`,
    accent: `hsl(${(hue + 140) % 360} 65% 45%)`,
  };
  const tagline = rng(genome, "tagline").pick(TAGLINES);
  const navR = rng(genome, "nav");
  const nav = [...NAV].sort(() => 0).filter((_, i) => i === 0 || navR.chance(70)).slice(0, 5);
  if (nav.length < 3) nav.push("Story", "Contact");

  const sections = [];
  for (let i = 0; i < count; i++) {
    const r = rng(genome, "section-" + i);
    const cards = [];
    const cardCount = r.range(2, 4);
    for (let c = 0; c < cardCount; c++) {
      cards.push({ value: r.range(3, 980).toLocaleString("en-GB"), label: r.pick(METRICS) });
    }
    sections.push({
      title: SECTION_TITLES[(r.int(SECTION_TITLES.length) + i) % SECTION_TITLES.length],
      body: [r.pick(SENTENCES), r.pick(SENTENCES)].join(" "),
      cards,
    });
  }

  const records = [];
  const recR = rng(genome, "records");
  for (let i = 0; i < count * 4; i++) {
    records.push({
      id: recR.pick(RECORD_KINDS) + "-" + String(recR.range(100, 9999)),
      value: recR.range(1, 500),
      group: "group-" + (1 + recR.int(count)),
    });
  }

  // Generated files (simulation output) — expanded size counts these bytes.
  const data = { name, species, hue, tagline, nav, sections, records };
  let files;
  if (species === "app") {
    files = {
      "app.json": JSON.stringify({ name, species, hue, tagline }, null, 2),
      "screens.json": JSON.stringify(sections.map((s, i) =>
        ({ screen: i + 1, title: s.title, body: s.body, cards: s.cards })), null, 2),
      "theme.css": `:root{--deep:${palette.deep};--mid:${palette.mid};--soft:${palette.soft};--accent:${palette.accent}}\n`,
      "README.md": `# ${name}\n\n${tagline}\n\nGrown by the Seed Protocol in-browser simulation.\n`,
    };
  } else if (species === "data") {
    files = {
      "dataset.json": JSON.stringify(records, null, 2),
      "schema.json": JSON.stringify({ fields: { id: "string", value: "int", group: "string" },
        records: records.length, hue }, null, 2),
      "README.md": `# ${name} dataset\n\n${tagline}\n\n${records.length} records in ${count} groups.\n`,
    };
  } else {
    const sectionsHtml = sections.map((s) =>
      `<section><h2>${esc(s.title)}</h2><p>${esc(s.body)}</p>` +
      s.cards.map((c) => `<div class="card"><b>${esc(c.value)}</b> ${esc(c.label)}</div>`).join("") +
      "</section>").join("\n");
    files = {
      "index.html": `<!doctype html>\n<title>${esc(name)}</title>\n<h1>${esc(name)}</h1>\n<p>${esc(tagline)}</p>\n${sectionsHtml}\n`,
      "styles.css": `body{font-family:Georgia,serif}h1{color:${palette.deep}}section{background:${palette.soft}}\n`,
      "app.js": `"use strict";\nconsole.log(${JSON.stringify(name + " grown deterministically")});\n`,
      "data.json": JSON.stringify(data, null, 2),
      "README.md": `# ${name}\n\n${tagline}\n\nGrown by the Seed Protocol in-browser simulation (not byte-identical to the Python core).\n`,
    };
  }

  const enc = new TextEncoder();
  const expanded = Object.values(files).reduce((n, c) => n + enc.encode(c).length, 0);
  // Canonical seed JSON: sorted keys, compact, genome as a bare integer.
  const traitJson = Object.keys(traits).sort()
    .map((k) => JSON.stringify(k) + ":" + JSON.stringify(traits[k])).join(",");
  const canonical = `{"generation":${seed.generation},"genome":${genome.toString()},` +
    `"parent":${seed.parent ? JSON.stringify(seed.parent) : "null"},` +
    `"species":${JSON.stringify(species)},"traits":{${traitJson}},"version":1}`;
  const seedBytes = enc.encode(canonical).length;

  let digest = 0xcbf29ce484222325n;
  for (const path of Object.keys(files).sort()) {
    const text = path + "\0" + files[path];
    for (let i = 0; i < text.length; i++) {
      digest ^= BigInt(text.charCodeAt(i) & 0xff);
      digest = (digest * 0x100000001b3n) & MASK64;
    }
  }
  return { name, tagline, nav, palette, sections, records, files,
           expanded, seedBytes, digest: digest.toString(16).padStart(16, "0") };
}

/* ---- UI ---- */
const $ = (id) => document.getElementById(id);
const els = {};
["genome-input", "randomise-btn", "species-select", "sections-input", "sections-output",
 "hue-input", "hue-output", "hue-auto", "grow-btn", "mutate-btn", "reset-lineage-btn",
 "seed-bytes", "expanded-bytes", "ratio", "generation", "parent-lineage", "digest",
 "status", "seed-visual", "growth-stages", "preview", "site-name", "file-list",
 "variant-strip", "genome-error", "loading", "seed-form", "honest-label",
].forEach((id) => { els[id] = $(id); });

const state = { generation: 0, parent: null, mutationRound: 0, lastGenome: null, busy: false };
const wait = (ms) => new Promise((res) => setTimeout(res, reducedMotion.matches ? 0 : ms));
const hex16 = (g) => g.toString(16).padStart(16, "0");

function setStatus(text) { els.status.textContent = "Status: " + text; }

function readSeed() {
  const raw = els["genome-input"].value.trim().toLowerCase().replace(/^0x/, "");
  if (!/^[0-9a-f]{1,16}$/.test(raw)) {
    els["genome-error"].hidden = false;
    els["genome-error"].textContent =
      "Error: genome must be 1 to 16 hex digits (0–9, a–f). Nothing was grown.";
    els["genome-input"].setAttribute("aria-invalid", "true");
    setStatus("error — invalid genome. Fix the hex digits and grow again.");
    return null;
  }
  els["genome-error"].hidden = true;
  els["genome-input"].removeAttribute("aria-invalid");
  const genome = BigInt("0x" + raw);
  els["genome-input"].value = hex16(genome);
  const traits = { sections: Number(els["sections-input"].value) };
  if (!els["hue-auto"].checked) traits.hue = Number(els["hue-input"].value);
  return { genome, species: els["species-select"].value, traits,
           generation: state.generation, parent: state.parent };
}

function setStage(stage) {
  els["seed-visual"].dataset.stage = stage;
  const order = ["seed", "sprout", "sections", "grown"];
  els["growth-stages"].querySelectorAll("li").forEach((li) => {
    li.classList.toggle("done", order.indexOf(li.dataset.stage) <= order.indexOf(stage));
  });
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

function renderPreview(seed, grown) {
  const preview = els.preview;
  preview.replaceChildren();
  const root = el("div", "grown");
  const nav = el("div", "grown-nav");
  nav.style.background = grown.palette.deep;
  nav.append(el("strong", null, grown.name));
  grown.nav.forEach((item) => nav.append(el("span", null, item)));
  root.append(nav);

  const hero = el("div", "grown-hero");
  hero.style.background = `linear-gradient(135deg, ${grown.palette.deep}, ${grown.palette.mid})`;
  hero.append(el("p", null, seed.species === "data" ? "Dataset" :
    seed.species === "app" ? "App skeleton" : "Web site"));
  hero.append(el("h3", null, grown.name));
  hero.append(el("p", null, grown.tagline));
  hero.append(el("span", "grown-cta",
    seed.species === "data" ? "Browse records" : "Start exploring"));
  root.append(hero);

  const sectionNodes = [];
  if (seed.species === "data") {
    const wrap = el("div", "grown-section");
    wrap.append(el("h4", null, `Records (${grown.records.length})`));
    const table = el("table", "grown-table");
    const head = el("tr");
    ["Record id", "Value", "Group"].forEach((h) => head.append(el("th", null, h)));
    table.append(head);
    grown.records.slice(0, 24).forEach((rec) => {
      const row = el("tr");
      row.append(el("td", null, rec.id), el("td", null, String(rec.value)), el("td", null, rec.group));
      table.append(row);
    });
    wrap.append(table);
    root.append(wrap);
    sectionNodes.push(wrap);
  } else {
    grown.sections.forEach((s, i) => {
      const wrap = el("div", "grown-section");
      wrap.append(el("h4", null,
        (seed.species === "app" ? `Screen ${i + 1}: ` : "") + s.title));
      wrap.append(el("p", null, s.body));
      const cards = el("div", "grown-cards");
      s.cards.forEach((c) => {
        const card = el("div", "grown-card");
        card.append(el("b", null, c.value), el("span", null, c.label));
        cards.append(card);
      });
      wrap.append(cards);
      root.append(wrap);
      sectionNodes.push(wrap);
    });
  }

  const footer = el("div", "grown-footer",
    `${grown.name} · generation ${seed.generation} · genome ${hex16(seed.genome)} · ` +
    "grown deterministically in your browser");
  footer.style.background = grown.palette.deep;
  root.append(footer);
  preview.append(root);
  return sectionNodes;
}

function renderCounters(seed, grown) {
  els["seed-bytes"].textContent = grown.seedBytes.toLocaleString("en-GB");
  els["expanded-bytes"].textContent = grown.expanded.toLocaleString("en-GB");
  els.ratio.textContent = (grown.expanded / grown.seedBytes).toFixed(1) + "×";
  els.generation.textContent = String(seed.generation);
  els["parent-lineage"].textContent = seed.parent
    ? "parent " + seed.parent
    : "none — this is a founding seed";
  els.digest.textContent = grown.digest;
  els["site-name"].textContent = grown.name;
  els["file-list"].replaceChildren(...Object.entries(grown.files).map(([path, content]) =>
    el("li", null, `${path} — ${new TextEncoder().encode(content).length} bytes`)));
}

async function grow(animate) {
  if (state.busy) return null;
  const seed = readSeed();
  if (!seed) return null;
  state.busy = true;
  els["grow-btn"].disabled = true;
  const grown = growSimulation(seed);
  const sectionNodes = renderPreview(seed, grown);
  renderCounters(seed, grown);
  state.lastGenome = seed.genome;

  if (animate && !reducedMotion.matches) {
    setStage("seed");
    setStatus("seed planted — genome " + hex16(seed.genome) + ".");
    await wait(450);
    setStage("sprout");
    setStatus("sprouting — palette hue " + grown.palette.hue + " degrees chosen.");
    await wait(550);
    setStage("sections");
    setStatus("sections unfurling — " + sectionNodes.length + " part(s) appearing.");
    for (const node of sectionNodes) { node.classList.add("visible"); await wait(140); }
  } else {
    sectionNodes.forEach((n) => n.classList.add("visible"));
  }
  setStage("grown");
  setStatus(`fully grown: “${grown.name}” (${seed.species}), generation ${seed.generation}, ` +
    `${grown.seedBytes} seed bytes expanded to ${grown.expanded} bytes. ` +
    "Grow the same genome again to verify it is identical.");
  els["grow-btn"].disabled = false;
  state.busy = false;
  return { seed, grown };
}

function mutate() {
  const seed = readSeed();
  if (!seed) return;
  state.mutationRound += 1;
  const strip = els["variant-strip"];
  strip.replaceChildren();
  for (let i = 0; i < 6; i++) {
    const r = rng(seed.genome ^ BigInt(state.mutationRound * 97 + i + 1), "mutate-" + i);
    let genome = seed.genome;
    const flips = r.range(2, 9);
    for (let f = 0; f < flips; f++) genome ^= 1n << BigInt(r.int(64));
    const variantSeed = { genome, species: seed.species,
      traits: { ...seed.traits }, generation: seed.generation + 1,
      parent: hex16(seed.genome) + " (generation " + seed.generation + ")" };
    const grown = growSimulation(variantSeed);
    const btn = el("button", "variant");
    btn.type = "button";
    btn.setAttribute("aria-label",
      `Load variant ${i + 1}: ${grown.name}, genome ${hex16(genome)}, ${flips} bits flipped`);
    const swatch = el("span", "swatch", grown.name);
    swatch.style.background = `linear-gradient(135deg, ${grown.palette.deep}, ${grown.palette.accent})`;
    const meta = el("span", "meta");
    meta.append(el("code", null, hex16(genome)),
      el("span", null, ` — ${flips} bits flipped, hue ${grown.palette.hue}°, ` +
        `${grown.expanded} bytes. Activate to load.`));
    btn.append(swatch, meta);
    btn.addEventListener("click", async () => {
      els["genome-input"].value = hex16(genome);
      state.generation = variantSeed.generation;
      state.parent = variantSeed.parent;
      setStatus(`variant ${i + 1} loaded — now generation ${state.generation}. Growing it.`);
      await grow(true);
      els["genome-input"].focus();
    });
    strip.append(btn);
  }
  setStatus("mutation complete: six variants grown below, each a button. " +
    "Activate one to load it as the current seed.");
}

els["seed-form"].addEventListener("submit", (e) => { e.preventDefault(); grow(true); });
els["mutate-btn"].addEventListener("click", mutate);
els["randomise-btn"].addEventListener("click", async () => {
  const bytes = new Uint8Array(8);
  crypto.getRandomValues(bytes);
  let genome = 0n;
  bytes.forEach((b) => { genome = (genome << 8n) | BigInt(b); });
  els["genome-input"].value = hex16(genome);
  state.generation = 0;
  state.parent = null;
  setStatus("random genome planted: " + hex16(genome) + " (new founding seed).");
  await grow(true);
});
els["reset-lineage-btn"].addEventListener("click", async () => {
  state.generation = 0;
  state.parent = null;
  setStatus("lineage reset — this genome is now a founding seed, generation 0.");
  await grow(false);
});
els["sections-input"].addEventListener("input", () => {
  els["sections-output"].textContent = els["sections-input"].value;
});
els["sections-input"].addEventListener("change", () => grow(false));
els["species-select"].addEventListener("change", () => grow(false));
els["hue-auto"].addEventListener("change", () => {
  els["hue-input"].disabled = els["hue-auto"].checked;
  els["hue-output"].textContent = els["hue-auto"].checked ? "auto" : els["hue-input"].value + "°";
  grow(false);
});
els["hue-input"].addEventListener("input", () => {
  els["hue-output"].textContent = els["hue-input"].value + "°";
});
els["hue-input"].addEventListener("change", () => grow(false));
els["genome-input"].addEventListener("change", () => grow(false));

/* First grow behind the loading state, then reveal. */
(async () => {
  await grow(false);
  els.loading.hidden = true;
})();
