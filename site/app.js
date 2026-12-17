(function () {
  const $ = (s) => document.querySelector(s);
  const q = $("#q"), list = $("#suggest"), tip = $("#tip");
  let columns = []; // location documents shown as columns; the US is always added last
  let meta = null, us = null, timer = null, active = -1, context = "";
  let lens = "Overview";
  const PEER_WORD = { metro: "metros", micro: "micro areas", county: "counties" };
  const ordinal = (n) => n + (["th", "st", "nd", "rd"][(n % 100 > 10 && n % 100 < 14) ? 0 : (n % 10 < 4 ? n % 10 : 0)] || "th");
  const rankText = (v, doc) => (v && v.rank ? `${ordinal(v.rank)} of ${v.of.toLocaleString("en-US")} ${PEER_WORD[doc.peer] || ""}`.trim() : "");
  const asOf = (p) => {
    if (!p) return "";
    let t = p.split(" (")[0].replace(/ annual,.*$/, " annual").replace(/, (information|manufacturing|NAICS|private).*$/i, "");
    return t.length > 34 ? t.slice(0, 32) + "…" : t;
  };

  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") n.className = v; else if (k === "text") n.textContent = v; else n.setAttribute(k, v);
    }
    for (const k of kids) if (k != null) n.append(k);
    return n;
  };
  const svgEl = (tag, attrs = {}) => {
    const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    return n;
  };

  // "Baltimore-Columbia-Towson, MD metro area" -> "Baltimore metro"; "Towson CDP, MD" -> "Towson, MD"
  const short = (d) => {
    if (!d) return "";
    if (d.level === "us") return "US";
    if (d.level === "cbsa") return d.name.split(/[-,]/)[0] + (/micro/i.test(d.name) ? " micro" : " metro");
    return d.name;
  };
  const placeName = (n) => n.replace(/ (CDP|city|town|village|borough|municipality)(?=,)/, "");
  const levelTag = (d) => (d.level === "cbsa" ? (/micro/i.test(d.name) ? "Micro area" : "Metro") : d.level === "county" ? "County" : "");

  // ---------- number formats
  const unitOf = (k) => (meta.metrics[k] || {}).unit || "";
  const RATE_UNITS = new Set(["%", "%/yr", "pts"]);
  function fmt(k, v, opts = {}) {
    if (v == null || Number.isNaN(v)) return "—";
    const m = meta.metrics[k] || {};
    const unit = m.unit || "";
    const signed = opts.signed ?? /growth|change|momentum|minus/i.test(m.label || "");
    const sign = (x, s) => (signed && x > 0 ? "+" : "") + s;
    const n1 = (x) => (Math.abs(x) < 0.05 ? 0 : x).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    if (Math.abs(v) < 0.05 && ["%", "%/yr", "pts"].includes(unit)) v = 0;
    const money = (x) => (Math.abs(x) >= 1e6 ? "$" + (x / 1e6).toFixed(2) + "M" : "$" + Math.round(x).toLocaleString("en-US"));
    switch (unit) {
      case "%": return sign(v, n1(v) + "%");
      case "%/yr": return sign(v, n1(v) + "%/yr");
      case "pts": return sign(v, n1(v) + " pts");
      case "$": return money(v);
      case "$/month": return "$" + Math.round(v).toLocaleString("en-US") + "/mo";
      case "thousands": return v >= 1000 ? (v / 1000).toFixed(2) + "M" : n1(v) + "K";
      case "ratio": return v.toFixed(2);
      case "count": return Math.round(v).toLocaleString("en-US");
      case "days": return Math.round(v) + " days";
      case "months": return n1(v) + " mo";
      case "thousand sq ft": return v >= 1000 ? (v / 1000).toFixed(2) + "M sf" : Math.round(v).toLocaleString("en-US") + "K sf";
      default: return sign(v, n1(v));
    }
  }
  // difference from the US: points for rates, percent for levels
  function vsUS(k, v, u) {
    if (v == null || u == null) return null;
    const unit = unitOf(k);
    if (RATE_UNITS.has(unit)) {
      const d = v - u;
      return { d: Math.abs(d) < 0.05 ? 0 : d, text: (d > 0 ? "+" : "") + d.toFixed(1) + " pts" };
    }
    if (unit === "per 1,000" || unit === "years") {
      const d = v - u;
      return { d: Math.abs(d) < 0.05 ? 0 : d, text: (d > 0 ? "+" : "") + d.toFixed(1) + (unit === "years" ? " yrs" : "") };
    }
    if (["count", "thousand sq ft", "thousands"].includes(unit) || !u) return null; // sizes aren't comparable to the US
    const d = (v / u - 1) * 100;
    return { d: Math.abs(d) < 0.5 ? 0 : d, text: Math.abs(d) < 0.5 ? "same" : (d > 0 ? "+" : "") + Math.round(d) + "%" };
  }

  // ---------- tooltip
  function showTip(text, x, y) { tip.textContent = text; tip.hidden = false; tip.style.left = x + 12 + "px"; tip.style.top = y + 12 + "px"; }
  const hideTip = () => (tip.hidden = true);

  // ---------- search
  async function runSearch(text) {
    let hits = [];
    try { hits = await DataAPI.search(text); } catch (e) { hits = []; }
    return hits;
  }
  q.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const text = q.value.trim();
      if (text.length < 2) { list.hidden = true; return; }
      const hits = await runSearch(text);
      list.replaceChildren(...hits.map((h, i) => {
        const tag = h.type === "place" ? "Town" : h.type === "county" ? "County" : "Metro";
        const li = el("li", { role: "option", "data-i": i },
          el("span", { class: "tag", text: tag }), el("span", { class: "nm", text: h.type === "place" ? placeName(h.name) : h.name }));
        if (columns.length) {
          const add = el("button", { type: "button", class: "add", text: "+ Compare" });
          add.addEventListener("mousedown", (ev) => { ev.preventDefault(); ev.stopPropagation(); pick(h, true); });
          li.append(add);
        }
        li.addEventListener("mousedown", (ev) => { ev.preventDefault(); pick(h, false); });
        return li;
      }));
      if (!hits.length) list.replaceChildren(el("li", { class: "none", text: "No match. Try \"Town, ST\", a county or a metro name." }));
      active = -1;
      list.hidden = false;
    }, 120);
  });
  q.addEventListener("keydown", (ev) => {
    const items = [...list.querySelectorAll("li[data-i]")];
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      active = Math.max(0, Math.min(items.length - 1, active + (ev.key === "ArrowDown" ? 1 : -1)));
      items.forEach((li, i) => li.classList.toggle("on", i === active));
    } else if (ev.key === "Enter" && items.length) {
      ev.preventDefault();
      items[Math.max(0, active)].dispatchEvent(new MouseEvent("mousedown"));
    } else if (ev.key === "Escape") list.hidden = true;
  });
  q.addEventListener("blur", () => setTimeout(() => (list.hidden = true), 150));

  async function pick(hit, compare) {
    list.hidden = true;
    q.value = "";
    q.blur();
    const ids = hit.go || [hit.id];
    const docs = (await Promise.all(ids.map((id) => DataAPI.location(id).catch(() => null)))).filter(Boolean);
    if (!docs.length) return;
    if (compare) {
      for (const d of docs) if (!columns.some((c) => c.id === d.id)) columns.push(d);
    } else {
      columns = docs;
      context = hit.type === "place"
        ? `${placeName(hit.name)} is a town, so you see the ${docs.length > 1 ? "county and metro" : "area"} it's in`
        : "";
    }
    update();
    window.scrollTo({ top: 0 });
  }
  async function addIds(ids) {
    const docs = (await Promise.all(ids.map((id) => DataAPI.location(id).catch(() => null)))).filter(Boolean);
    for (const d of docs) if (!columns.some((c) => c.id === d.id)) columns.push(d);
    update();
  }
  function update() {
    const lensPart = lens !== "Overview" ? "&type=" + encodeURIComponent(lens) : "";
    history.replaceState(null, "", columns.length ? "#loc=" + columns.map((c) => c.id).join(",") + lensPart : location.pathname);
    render();
  }

  // ---------- header: chips and related places
  function renderHead() {
    $("#context").textContent = context;
    const chips = columns.map((c, i) => {
      const x = el("button", { type: "button", class: "x", "aria-label": "Remove " + c.name, text: "×" });
      x.addEventListener("click", () => { columns.splice(i, 1); if (!columns.length) context = ""; update(); });
      return el("span", { class: "chip" + (i === 0 ? " first" : "") }, el("span", { class: "tag", text: levelTag(c) }), el("span", { text: c.name }), x);
    });
    const add = el("button", { type: "button", class: "chip chip-add", text: "+ Add a location to compare" });
    add.addEventListener("click", () => { q.focus(); });
    $("#chips").replaceChildren(...chips, add);

    const rel = $("#related");
    rel.replaceChildren();
    const first = columns[0];
    const want = [];
    for (const p of first.parents || []) if (!columns.some((c) => c.id === p)) want.push(["Part of", p]);
    for (const p of (first.counties || []).slice(0, 40)) if (!columns.some((c) => c.id === p)) want.push(["Counties in this metro", p]);
    if (!want.length) return;
    Promise.all(want.map(([, id]) => DataAPI.location(id).catch(() => null))).then((docs) => {
      let lastLbl = null;
      want.forEach(([lbl, id], i) => {
        const d = docs[i];
        if (!d) return;
        if (lbl !== lastLbl) { rel.append(el("span", { class: "lbl", text: lbl + ":" })); lastLbl = lbl; }
        const b = el("button", { type: "button", title: "Add as a column", text: "+ " + (d.level === "cbsa" ? d.name : d.name.replace(/, [A-Z]{2}$/, "")) });
        b.addEventListener("click", () => addIds([id]));
        rel.append(b);
      });
    });
  }

  // ---------- key numbers
  const KEY = [
    { k: "pop_k", sub: "pop_g5", subl: "over 5 years", series: "Population", label: "Population" },
    { k: "jobs_k", sub: "job_g1", subl: "jobs, last 12 months", series: "Nonfarm jobs", label: "Nonfarm jobs" },
    { k: "unemp", sub: "unemp_chg", subl: "vs a year earlier", series: "Unemployment rate", label: "Unemployment rate" },
    { k: "med_hhi", sub: "inc_g5_real", subl: "real, about 5 years", label: "Median household income" },
    { k: "zori", sub: "zori_g1", subl: "last 12 months", series: "zori", label: "Typical asking rent (Zillow)", alt: { k: "median_rent", sub: "rent_g5_real", subl: "real, about 5 years", label: "Median gross rent (Census)" } },
    { k: "zhvi", sub: "zhvi_g1", subl: "last 12 months", series: "zhvi", label: "Typical home value (Zillow)", alt: { k: "home_value", label: "Median home value (Census)" } },
    { k: "fmr_2br", sub: "fmr_g1", subl: "last year", series: "HUD Fair Market Rent", label: "HUD Fair Market Rent, 2-bed" },
    { k: "fed_lease_ksf", sub: "fed_lease_exp24_share", subl: "expires within 24 months", label: "Federally leased space", subPlain: true },
  ];
  function seriesFor(doc, name) {
    if (!name || !doc.series) return null;
    const key = Object.keys(doc.series).find((s) => s.startsWith(name));
    const pts = key ? doc.series[key] : null;
    return pts && pts.length > 2 ? pts.slice(-24) : null;
  }
  function spark(pts) {
    const W = 200, H = 38, P = 3;
    const vals = pts.map((p) => p[1]);
    const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
    const x = (i) => P + (i * (W - 2 * P)) / (pts.length - 1);
    const y = (v) => H - P - ((v - lo) / span) * (H - 2 * P);
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img", "aria-label": `Trend from ${pts[0][0]} to ${pts[pts.length - 1][0]}` });
    svg.append(svgEl("path", { d: pts.map((p, i) => (i ? "L" : "M") + x(i).toFixed(1) + " " + y(p[1]).toFixed(1)).join(" "), fill: "none", stroke: "var(--spark)", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round", "vector-effect": "non-scaling-stroke" }));
    const last = pts.length - 1;
    svg.append(svgEl("circle", { cx: x(last), cy: y(pts[last][1]), r: 3.5, fill: "var(--accent)" }));
    const dot = svgEl("circle", { r: 4, fill: "var(--text)", visibility: "hidden" });
    svg.append(dot);
    svg.addEventListener("mousemove", (ev) => {
      const r = svg.getBoundingClientRect();
      const i = Math.max(0, Math.min(last, Math.round(((ev.clientX - r.left) / r.width) * last)));
      dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(pts[i][1])); dot.setAttribute("visibility", "visible");
      showTip(`${String(pts[i][0]).slice(0, 7)}: ${Number(pts[i][1]).toLocaleString("en-US", { maximumFractionDigits: 1 })}`, ev.clientX, ev.clientY);
    });
    svg.addEventListener("mouseleave", () => { dot.setAttribute("visibility", "hidden"); hideTip(); });
    return svg;
  }
  const SERIES_OF = { pop_k: "Population", jobs_k: "Nonfarm jobs", unemp: "Unemployment rate", zori: "zori", zhvi: "zhvi", fmr_2br: "HUD Fair Market Rent", pcpi: "Per-capita personal income" };
  function lensCards(d, keys) {
    const cards = [];
    for (const k of keys) {
      const v = d.metrics[k];
      if (!v || v.value == null) continue;
      const m = meta.metrics[k];
      const card = el("div", { class: "card", title: `${m.label}: ${v.period}. Source: ${v.source}` },
        el("span", { class: "lbl", text: m.label }),
        el("span", { class: "val", text: fmt(k, v.value) }));
      const uv = us && us.metrics[k];
      if (uv && uv.value != null && d.level !== "us") card.append(el("span", { class: "cmp", text: "US: " + fmt(k, uv.value) }));
      const r = rankText(v, d);
      if (r) card.append(el("span", { class: "rk", text: "Ranks " + r }));
      card.append(el("span", { class: "rk", text: "As of " + asOf(v.period) }));
      const pts = seriesFor(d, SERIES_OF[k]);
      if (pts) card.append(spark(pts));
      cards.push(card);
    }
    return cards;
  }
  function renderCards() {
    const d = columns[0];
    $("#key-title").textContent = (lens === "Overview" ? "Key numbers for " : `What matters for ${lens.toLowerCase()} in `) + short(d);
    if (lens !== "Overview" && meta.lenses && meta.lenses[lens]) {
      $("#cards").replaceChildren(...lensCards(d, meta.lenses[lens].key));
      return;
    }
    const cards = [];
    for (let spec of KEY) {
      if (!d.metrics[spec.k] && spec.alt && d.metrics[spec.alt.k]) spec = spec.alt;
      const v = d.metrics[spec.k];
      if (!v || v.value == null) continue;
      const card = el("div", { class: "card", title: `${meta.metrics[spec.k].label}: ${v.period}. Source: ${v.source}` },
        el("span", { class: "lbl", text: spec.label }),
        el("span", { class: "val", text: fmt(spec.k, v.value) }));
      const s = spec.sub && d.metrics[spec.sub];
      if (s && s.value != null) {
        const txt = spec.subPlain ? fmt(spec.sub, s.value, { signed: false }) : fmt(spec.sub, s.value, { signed: true });
        const cls = spec.subPlain || Math.abs(s.value) < 0.05 ? "" : s.value > 0 ? "up" : "down";
        card.append(el("span", { class: "sub" }, el("span", { class: cls, text: txt }), " " + spec.subl));
      }
      const uv = us && us.metrics[spec.k];
      if (uv && uv.value != null && d.level !== "us" && !["fed_lease_ksf", "pop_k", "jobs_k"].includes(spec.k)) {
        card.append(el("span", { class: "cmp", text: "US: " + fmt(spec.k, uv.value) }));
      } else if (spec.sub && us && us.metrics[spec.sub] && d.level !== "us") {
        card.append(el("span", { class: "cmp", text: "US: " + fmt(spec.sub, us.metrics[spec.sub].value, { signed: !spec.subPlain }) + " " + spec.subl }));
      }
      const r = rankText(v, d);
      if (r) card.append(el("span", { class: "rk", text: "Ranks " + r }));
      const pts = seriesFor(d, spec.series);
      if (pts) card.append(spark(pts));
      cards.push(card);
    }
    $("#cards").replaceChildren(...cards);
  }

  // ---------- tables
  function renderSections() {
    const cols = [...columns, us].filter(Boolean);
    const single = columns.length === 1;
    const nav = [], secs = [];
    const order = (lens !== "Overview" && meta.lenses && meta.lenses[lens]) ? meta.lenses[lens].sections : [];
    const sections = meta.sections.map((x, i) => [x, i]).sort((a, b) => {
      const ia = order.indexOf(a[0][0]), ib = order.indexOf(b[0][0]);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a[1] - b[1];
    });
    sections.forEach(([[section, keys], si]) => {
      const present = keys.filter((k) => cols.some((c) => c.metrics[k] && c.metrics[k].value != null));
      if (!present.length) return;
      const id = "s" + si;
      nav.push(el("a", { href: "#" + id, text: section.replace("Market data from ", "") }));
      const head = el("tr", {}, el("th", { text: "Measure" }),
        ...cols.map((c) => el("th", { class: "num" + (c === us ? " us" : ""), text: short(c) })),
        single ? el("th", { class: "num", text: "vs US" }) : null,
        el("th", { text: "As of" }),
        el("th", { class: "src", text: "Source" }));
      const rows = present.map((k) => {
        const m = meta.metrics[k];
        const tr = el("tr", {}, el("th", { scope: "row", text: m.label }));
        for (const c of cols) {
          const v = c.metrics[k];
          const has = v && v.value != null;
          const td = el("td", { class: "num" + (c === us ? " us" : "") + (has ? "" : " blank"), text: has ? fmt(k, v.value) : "—" });
          if (has) td.title = `${v.period} · ${v.source}`;
          if (has && v.rank && c !== us) td.append(el("span", { class: "rk", text: `${ordinal(v.rank)} of ${v.of.toLocaleString("en-US")}` }));
          tr.append(td);
        }
        if (single) {
          const a = columns[0].metrics[k], u = us && us.metrics[k];
          const d = a && u ? vsUS(k, a.value, u.value) : null;
          tr.append(el("td", { class: "num vs " + (d ? (d.d > 0 ? "up" : d.d < 0 ? "down" : "") : "muted"), text: d ? d.text : "" }));
        }
        const first = cols.map((c) => c.metrics[k]).find((v) => v && v.value != null);
        tr.append(el("td", { class: "asof", title: first ? first.period : "", text: first ? asOf(first.period) : "" }));
        const src = el("td", { class: "src" },
          el("a", { href: (first && first.page) || m.page, target: "_blank", rel: "noopener noreferrer", text: m.source }));
        tr.append(src);
        return tr;
      });
      secs.push(el("section", { class: "sec", id },
        el("h3", { text: section }),
        el("div", { class: "tablewrap" }, el("table", {},
          el("colgroup", {}, el("col", { class: "c-measure" }), ...cols.map(() => el("col", {})), single ? el("col", {}) : null, el("col", { class: "c-asof" }), el("col", { class: "c-src" })),
          el("thead", {}, head), el("tbody", {}, ...rows)))));
    });
    $("#secnav").replaceChildren(...nav);
    $("#sections").replaceChildren(...secs);
  }

  function renderNotes() {
    const names = columns.map((c) => c.name.replace(/ metro area| micro area/i, ""));
    const notes = columns.flatMap((c) => c.notes || []).concat((meta.notes || []).filter((n) => names.some((nm) => n.includes(nm))));
    $("#notes").replaceChildren(...(notes.length ? notes : ["No notes for these locations."]).map((n) => el("li", { text: n.trim() })));
  }

  function renderLens() {
    const names = ["Overview", ...Object.keys(meta.lenses || {})];
    $("#lens").replaceChildren(...names.map((n) => {
      const b = el("button", { type: "button", role: "radio", "aria-checked": String(n === lens), text: n });
      b.addEventListener("click", () => { lens = n; try { localStorage.setItem("lens", n); } catch (_) {} update(); });
      return b;
    }));
  }
  function render() {
    $("#home").hidden = columns.length > 0;
    $("#result").hidden = columns.length === 0;
    document.title = columns.length ? short(columns[0]) + " · Market lookup" : "Market lookup";
    if (!columns.length) return;
    renderHead();
    renderLens();
    renderCards();
    $("#print-head").textContent = `Market lookup · ${columns.map((c) => c.name).join(" · ")} vs US${lens !== "Overview" ? " · " + lens + " view" : ""} · data refreshed ${meta.built} · ${location.href}`;
    renderSections();
    renderNotes();
  }

  // ---------- tools
  $("#showsrc").addEventListener("change", (e) => {
    document.body.classList.toggle("sources", e.target.checked);
    try { localStorage.setItem("showsrc", e.target.checked ? "1" : ""); } catch (_) {}
  });
  $("#print").addEventListener("click", () => window.print());
  $("#copy").addEventListener("click", async (e) => {
    try { await navigator.clipboard.writeText(location.href); e.target.textContent = "Copied"; } catch (_) { e.target.textContent = "Copy failed"; }
    setTimeout(() => (e.target.textContent = "Copy link"), 1500);
  });
  $("#csv").addEventListener("click", () => {
    const cols = [...columns, us].filter(Boolean);
    const rows = [["location", "metric", "label", "value", "unit", "period", "source", "source_page", "request"]];
    for (const c of cols) for (const [k, v] of Object.entries(c.metrics)) {
      const m = meta.metrics[k] || {};
      rows.push([c.name, k, m.label, v.value, m.unit, v.period, v.source, v.page, v.request]);
    }
    const csv = rows.map((r) => r.map((x) => `"${String(x ?? "").replace(/"/g, '""')}"`).join(",")).join("\n");
    const a = el("a", { href: URL.createObjectURL(new Blob([csv], { type: "text/csv" })), download: "market_lookup_" + columns.map((c) => c.id).join("_") + ".csv" });
    document.body.append(a); a.click(); a.remove();
  });

  // ---------- start
  (async function init() {
    try {
      meta = await DataAPI.meta();
      us = await DataAPI.location("us");
    } catch (e) {
      $("#home").replaceChildren(el("p", { text: "The data isn't available yet. If you're running this locally, build it first with pipeline/national.py." }));
      return;
    }
    try { if (localStorage.getItem("showsrc")) { $("#showsrc").checked = true; document.body.classList.add("sources"); } } catch (_) {}
    const built = `Data last refreshed ${meta.built}.`;
    $("#built").textContent = built;
    $("#built-home").textContent = built;
    $("#blindlist").replaceChildren(...meta.blind_spots.map((b) => el("li", { text: b })));
    for (const ex of ["Annapolis, MD", "Towson, MD", "Raleigh, NC", "Charleston, SC", "Trenton, NJ"]) {
      const b = el("button", { type: "button", text: ex });
      b.addEventListener("click", async () => {
        const hits = await runSearch(ex);
        if (hits.length) pick(hits[0], false);
        else { b.disabled = true; b.title = "Not in this build"; }
      });
      $("#examples").append(b);
    }
    try { const l = localStorage.getItem("lens"); if (l && (l === "Overview" || (meta.lenses || {})[l])) lens = l; } catch (_) {}
    const t = location.hash.match(/type=([^&]+)/);
    if (t && (meta.lenses || {})[decodeURIComponent(t[1])]) lens = decodeURIComponent(t[1]);
    const m = location.hash.match(/loc=([^&]+)/);
    if (m) {
      const ids = m[1].split(",").filter((x) => /^[a-z]+(-\d+)?$/.test(x));
      columns = (await Promise.all(ids.map((id) => DataAPI.location(id).catch(() => null)))).filter(Boolean);
    }
    render();
  })();
})();
