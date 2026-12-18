// The page's only way to get data. It asks three things: the metric list, places matching some text,
// and one location. Today the answers are files built ahead of time (data/...). To switch to a live
// server later, set window.MARKET_CONFIG = {mode: "live", base: "https://your-server/api"} in config.js;
// the server returns the same JSON from /meta, /search?q= and /location/<id>.
window.DataAPI = (function () {
  const CONFIG = Object.assign({ mode: "static", base: "data" }, window.MARKET_CONFIG || {});
  const live = CONFIG.mode === "live";
  let index = null, indexing = null, meta = null, zipList = null;
  const cache = new Map();

  async function getJSON(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`${r.status} ${url}`);
    return r.json();
  }

  // ---------- search: normalise, expand abbreviations, score, rank by size
  const STATES = { alabama: "al", alaska: "ak", arizona: "az", arkansas: "ar", california: "ca", colorado: "co", connecticut: "ct",
    delaware: "de", "district of columbia": "dc", florida: "fl", georgia: "ga", hawaii: "hi", idaho: "id", illinois: "il", indiana: "in",
    iowa: "ia", kansas: "ks", kentucky: "ky", louisiana: "la", maine: "me", maryland: "md", massachusetts: "ma", michigan: "mi",
    minnesota: "mn", mississippi: "ms", missouri: "mo", montana: "mt", nebraska: "ne", nevada: "nv", "new hampshire": "nh",
    "new jersey": "nj", "new mexico": "nm", "new york": "ny", "north carolina": "nc", "north dakota": "nd", ohio: "oh", oklahoma: "ok",
    oregon: "or", pennsylvania: "pa", "rhode island": "ri", "south carolina": "sc", "south dakota": "sd", tennessee: "tn", texas: "tx",
    utah: "ut", vermont: "vt", virginia: "va", washington: "wa", "west virginia": "wv", wisconsin: "wi", wyoming: "wy", "puerto rico": "pr" };
  const ABBR = new Set(Object.values(STATES));
  const WORDS = { saint: "st", ste: "st", fort: "ft", mount: "mt", "st.": "st", "ft.": "ft", "mt.": "mt" };
  const DROP = new Set(["county", "metro", "area", "city", "town", "of", "the", "msa", "parish", "borough", "cdp", "micro"]);

  const norm = (s) => s.toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/[’']/g, "")
    .replace(/[^a-z0-9 ,.-]/g, " ").replace(/\./g, ". ").replace(/[-]/g, " ").replace(/\s+/g, " ").trim();
  const words = (s) => s.split(/[\s,]+/).filter(Boolean).map((w) => WORDS[w] || w.replace(/\.$/, "")).filter((w) => !DROP.has(w));

  // pull a state out of the query: "annapolis md", "annapolis, maryland", "maryland annapolis"
  function parse(q) {
    let t = norm(q);
    let state = null;
    for (const [name, ab] of Object.entries(STATES).sort((a, b) => b[0].length - a[0].length)) {
      const re = new RegExp(`(^|[\\s,])${name}($|[\\s,])`);
      if (re.test(t) && t.replace(re, " ").trim()) { state = ab; t = t.replace(re, " "); break; }
    }
    // words like "county" or "metro" aren't matched as names but say which kind of place is wanted
    const raw = t.split(/[\s,]+/);
    const kind = raw.includes("county") || raw.includes("parish") ? "county" : raw.some((w) => ["metro", "msa", "area"].includes(w)) ? "metro"
      : raw.includes("micro") ? "micro" : raw.includes("city") ? "city" : raw.includes("town") ? "town" : null;
    let ws = words(t);
    if (!state && ws.length > 1 && ABBR.has(ws[ws.length - 1])) state = ws.pop();
    return { ws, state, kind };
  }

  // one-letter typo tolerance for longer words (insert, delete, substitute or swap)
  function near(a, b) {
    if (Math.abs(a.length - b.length) > 1 || a.length < 5) return false;
    let i = 0, j = 0, edits = 0;
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { i++; j++; continue; }
      if (++edits > 1) return false;
      if (a[i + 1] === b[j] && a[i] === b[j + 1]) { i += 2; j += 2; continue; } // swap
      if (a.length > b.length) i++; else if (b.length > a.length) j++; else { i++; j++; }
    }
    return edits + (a.length - i) + (b.length - j) <= 1;
  }

  function prepare(items) {
    for (const it of items) {
      const [place, st] = norm(it.name).split(",");
      it._w = words(place || "");
      it._s = (st || "").trim().split(" ")[0]; // metros like "Philadelphia-Camden, PA-NJ-DE" list several states
      it._ss = (it.name.split(",")[1] || "").toLowerCase().match(/[a-z]{2}/g) || [];
    }
    return items;
  }

  const TYPE_BONUS = { metro: 3, county: 2, place: 1, micro: 0 };
  function rank(items, q) {
    const { ws, state, kind } = parse(q);
    if (!ws.length) return [];
    const out = [];
    for (const it of items) {
      if (state && !it._ss.includes(state)) continue;
      let score = 0, ok = true;
      for (let k = 0; k < ws.length; k++) {
        const w = ws[k], last = k === ws.length - 1;
        let best = 0;
        for (let m = 0; m < it._w.length; m++) {
          const t = it._w[m];
          let sc = 0;
          if (t === w) sc = 10;
          else if (last && t.startsWith(w)) sc = 6 + Math.min(3, w.length / 2); // still typing
          else if (t.startsWith(w) && w.length >= 3) sc = 5;
          else if (near(w, t)) sc = 4;
          if (sc && m === k) sc += 2; // words in the same order
          if (sc && m === 0) sc += 2; // the main name (Baltimore in Baltimore-Columbia-Towson)
          best = Math.max(best, sc);
        }
        if (!best) { ok = false; break; }
        score += best;
      }
      if (!ok) continue;
      if (it._w.length === ws.length) score += 3; // the whole name was typed
      score += TYPE_BONUS[it.type] || 0;
      if (kind && ((kind === it.type && (kind !== "county" || /county|parish|borough/i.test(it.name))) || ((kind === "city" || kind === "town") && new RegExp(` ${kind}\\b`, "i").test(it.name)))) score += 8;
      score += Math.log10((it.p || 0) + 1) * 0.8; // bigger places first among equals
      out.push([score, it]);
    }
    out.sort((a, b) => b[0] - a[0] || a[1].name.length - b[1].name.length);
    return out.map((x) => x[1]);
  }

  function loadIndex() {
    if (!indexing) indexing = getJSON(`${CONFIG.base}/search.json`).then((d) => (index = prepare(d)));
    return indexing;
  }

  return {
    mode: CONFIG.mode,
    async meta() {
      if (!meta) meta = await getJSON(live ? `${CONFIG.base}/meta` : `${CONFIG.base}/meta.json`);
      return meta;
    },
    preload() { if (!live) loadIndex().catch(() => {}); },
    async search(q) {
      if (live) return getJSON(`${CONFIG.base}/search?q=${encodeURIComponent(q)}`);
      const z = q.trim().match(/^(\d{5})(-\d{4})?$/);
      if (z) { // a ZIP code: its page, opened next to its main county and metro
        if (!zipList) zipList = getJSON(`${CONFIG.base}/zips.json`).then((a) => new Set(a)).catch(() => new Set());
        if (!(await zipList).has(z[1])) return [{ type: "nozip", name: z[1] }];
        try {
          const d = await this.location(`zcta-${z[1]}`);
          return [{ id: d.id, name: d.name, type: "zip", go: [d.id, ...(d.parents || [])] }];
        } catch (_) { return [{ type: "nozip", name: z[1] }]; }
      }
      await loadIndex();
      return rank(index, q).slice(0, 10);
    },
    // places that aren't Census towns (Hunt Valley, MD): where they are, from the USGS names file
    async alias(q) {
      const { ws, state } = parse(q);
      const name = ws.join(" ");
      if (!name) return [];
      const letter = name.replace(/[^a-z]/g, "")[0] || "_";
      let shard;
      try { shard = await getJSON(`${CONFIG.base}/alias/${letter}.json`); } catch (_) { return []; }
      await loadIndex().catch(() => {});
      const nameOf = (id) => ((index || []).find((it) => it.id === id) || {}).name || "";
      const want = (k) => { const [n, st] = k.split("|"); return words(n).join(" ") === name && (!state || st === state); };
      return Object.entries(shard).filter(([k]) => want(k)).slice(0, 5).map(([k, r]) => {
        const [n, st] = k.split("|");
        return { name: n.replace(/\b\w/g, (c) => c.toUpperCase()) + ", " + st.toUpperCase(), zip: r[0], county: r[1], countyName: nameOf(r[1]), town: r[2], townName: r[3], miles: r[4], zips: r[5] || [r[0]], curated: !!r[6] };
      });
    },
    // the source manifest with this build's status (footer, CSV "Sources" section); null if the build predates it
    sources() { if (!this._src) this._src = getJSON(`${CONFIG.base}/sources.json`).catch(() => null); return this._src; },
    screen(st) { return getJSON(st ? `${CONFIG.base}/screen/${st}.json` : `${CONFIG.base}/screen/index.json`); },
    async location(id) {
      if (!cache.has(id)) cache.set(id, getJSON(live ? `${CONFIG.base}/location/${id}` : `${CONFIG.base}/loc/${id}.json`).catch((e) => { cache.delete(id); throw e; }));
      return cache.get(id);
    },
  };
})();
