// The page's only way to get data. It asks two things: find places matching some text, and
// give me one location. Today the answers are files built ahead of time (data/...). To switch to
// a live server later, set window.MARKET_CONFIG = {mode: "live", base: "https://your-server/api"}
// in config.js; the server returns the same JSON from /search?q=, /location/<id> and /meta.
window.DataAPI = (function () {
  const CONFIG = Object.assign({ mode: "static", base: "data" }, window.MARKET_CONFIG || {});
  const live = CONFIG.mode === "live";
  let index = null;
  let meta = null;
  const cache = new Map();

  async function getJSON(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`${r.status} ${url}`);
    return r.json();
  }

  const norm = (s) => s.toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9 ,]/g, " ").replace(/\s+/g, " ").trim();
  const TYPE_ORDER = { metro: 0, county: 1, place: 2 };

  function rank(items, q) {
    const qn = norm(q);
    if (!qn) return [];
    const [placePart, statePart] = qn.split(",").map((x) => (x || "").trim());
    const words = placePart.split(" ").filter(Boolean);
    const out = [];
    for (const it of items) {
      const n = it._n || (it._n = norm(it.name));
      const [itPlace, itState] = n.split(",").map((x) => (x || "").trim());
      if (statePart && !(itState || "").startsWith(statePart)) continue;
      if (!words.every((w) => itPlace.includes(w))) continue;
      let score = TYPE_ORDER[it.type] ?? 3;
      if (itPlace.startsWith(placePart)) score -= 3;
      if (itPlace === placePart || itPlace === placePart + " city" || itPlace === placePart + " county") score -= 3;
      out.push([score, it.name.length, it]);
    }
    out.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    return out.map((x) => x[2]);
  }

  return {
    mode: CONFIG.mode,
    async meta() {
      if (!meta) meta = await getJSON(live ? `${CONFIG.base}/meta` : `${CONFIG.base}/meta.json`);
      return meta;
    },
    async search(q) {
      if (live) return getJSON(`${CONFIG.base}/search?q=${encodeURIComponent(q)}`);
      if (!index) index = await getJSON(`${CONFIG.base}/search.json`);
      return rank(index, q).slice(0, 12);
    },
    async location(id) {
      if (!cache.has(id)) cache.set(id, getJSON(live ? `${CONFIG.base}/location/${id}` : `${CONFIG.base}/loc/${id}.json`));
      return cache.get(id);
    },
  };
})();
