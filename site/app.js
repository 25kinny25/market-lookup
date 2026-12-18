(function () {
  const $ = (s) => document.querySelector(s);
  const q = $("#q"), list = $("#suggest"), tip = $("#tip");
  let columns = []; // location documents shown as columns; the US is always added last
  let meta = null, us = null, timer = null, active = -1, context = "";
  let lens = "Overview";
  const PEER_WORD = { metro: "metros", micro: "micro areas", county: "counties", place: "towns" };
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
  const levelTag = (d) => (d.level === "cbsa" ? (/micro/i.test(d.name) ? "Micro area" : "Metro") : d.level === "county" ? "County" : d.level === "place" ? "Town" : "");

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
    const money = (x) => (x < 0 ? "−" : "") + (Math.abs(x) >= 1e9 ? "$" + (Math.abs(x) / 1e9).toFixed(2) + "B" : Math.abs(x) >= 1e6 ? "$" + (Math.abs(x) / 1e6).toFixed(2) + "M" : "$" + Math.round(Math.abs(x)).toLocaleString("en-US"));
    switch (unit) {
      case "%": return sign(v, n1(v) + "%");
      case "%/yr": return sign(v, n1(v) + "%/yr");
      case "pts": return sign(v, n1(v) + " pts");
      case "$": return money(v);
      case "$/month": return "$" + Math.round(v).toLocaleString("en-US") + "/mo";
      case "thousands": return v >= 1000 ? (v / 1000).toFixed(2) + "M" : n1(v) + "K";
      case "ratio": return v.toFixed(2);
      case "count": return Math.round(v).toLocaleString("en-US");
      case "year": return String(Math.round(v));
      case "$/sf": return "$" + Math.round(v).toLocaleString("en-US") + "/sf";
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
    if (["count", "thousand sq ft", "thousands"].includes(unit) || ["fed_contracts", "irs_net_agi"].includes(k) || !u) return null; // sizes aren't comparable to the US
    const d = (v / u - 1) * 100;
    return { d: Math.abs(d) < 0.5 ? 0 : d, text: Math.abs(d) < 0.5 ? "same" : (d > 0 ? "+" : "") + Math.round(d) + "%" };
  }

  // better or worse than the US for a landlord's demand case; 0 when it depends (prices, rents, sizes)
  function judge(k, v, u) {
    if (u == null && k === "net_mig_per1k") u = 0; // domestic moves net to zero nationally
    const b = (meta.metrics[k] || {}).better || 0;
    const d = vsUS(k, v, u);
    if (!b || !d || !d.d) return "";
    return d.d * b > 0 ? "good" : "bad";
  }
  // why a cell is empty: the source failed for this place, the source was down for the whole build, or it isn't published
  function missing(k, doc) {
    const step = (meta.metrics[k] || {}).step || "";
    const f = doc.failed || {};
    const hit = Object.keys(f).find((s) => step && s.includes(step));
    if (hit) return { cls: "fail", text: "Source failed", title: `${step} failed for this place in the last refresh: ${f[hit]}` };
    if (step && (meta.down || []).includes(step)) return { cls: "fail", text: "Source down", title: `${step} returned no data in the last refresh. It will retry at the next weekly refresh.` };
    if (doc.level === "place") return { cls: "", text: "—", title: "Published only for counties and metros. See the county column for this figure." };
    return { cls: "", text: "—", title: "Not published for this geography (or suppressed for privacy)" };
  }

  // ---------- takeaways: plain sentences built only from the numbers on the page
  function takeaways(d) {
    const g = (k) => (d.metrics[k] && d.metrics[k].value != null ? d.metrics[k].value : null);
    const u = (k) => (us && us.metrics[k] && us.metrics[k].value != null ? us.metrics[k].value : null);
    const p1 = (x) => (x > 0 ? "+" : "") + (Math.abs(x) < 0.05 ? 0 : x).toFixed(1) + "%";
    const pace = (a, b, tol) => (b == null ? "" : Math.abs(a - b) < tol ? "in line with the US" : a > b ? "faster than the US" : "slower than the US");
    const vs = (a, b, tol = 0.5) => (b == null ? "" : ` vs ${p1(b)} nationally (${pace(a, b, tol)})`);
    const name = short(d), out = [], gaps = [];
    // demand: people
    if (g("pop_g5") != null) {
      let t = `Population changed ${p1(g("pop_g5"))} over 5 years${vs(g("pop_g5"), u("pop_g5"))}`;
      if (g("pop_g10") != null) t += `, and ${p1(g("pop_g10"))} over 10 years`;
      if (g("net_mig_per1k") != null) t += `; net domestic migration ${g("net_mig_per1k") >= 0 ? "added" : "took away"} about ${Math.abs(g("net_mig_per1k")).toFixed(1)} residents per 1,000 a year`;
      out.push(t + ".");
    } else gaps.push("population growth");
    // demand: jobs
    const jk = g("job_g1") != null ? "job_g1" : g("job_g1_annual") != null ? "job_g1_annual" : null;
    if (jk || g("office_jobs_g5") != null) {
      const parts = [];
      if (jk) {
        const per = d.metrics[jk].period.replace(/ \((BLS monthly survey|QCEW)\)/, "");
        const what = jk === "job_g1" ? `from ${per} (BLS monthly survey)` : `in the latest full year (${per.replace(" annual averages", "")}, QCEW annual averages)`;
        parts.push(`Total jobs changed ${p1(g(jk))} ${what}${vs(g(jk), u(jk), 0.3)}`);
      }
      if (g("office_jobs_g5") != null) parts.push(`office-using jobs (finance, professional services, information) ${p1(g("office_jobs_g5"))} from ${(d.metrics.office_jobs_g5.period.match(/^\d{4}-\d{4}/) || ["2019 to the latest year"])[0].replace("-", " to ")} (QCEW annual averages)${vs(g("office_jobs_g5"), u("office_jobs_g5"))}`);
      else gaps.push("office-using jobs");
      out.push(parts.join("; ") + ".");
    } else if (d.level !== "place") gaps.push("job growth");
    // income
    if (g("inc_g5_real") != null || g("pcpi_g5_real") != null) {
      const k = g("inc_g5_real") != null ? "inc_g5_real" : "pcpi_g5_real";
      const what = k === "inc_g5_real" ? "Median household income" : "Per-capita income";
      out.push(`${what} ${g(k) >= 0 ? "rose" : "fell"} ${Math.abs(g(k)).toFixed(1)}% after inflation over about 5 years${vs(g(k), u(k))}.`);
    } else gaps.push("income growth");
    // pricing
    const rk = g("zori_g1") != null ? ["zori_g1", "Asking rents (Zillow)", "in the last 12 months"] : g("fmr_g1") != null ? ["fmr_g1", "HUD Fair Market Rents", "this year"] : null;
    if (rk) {
      let t = `${rk[1]} moved ${p1(g(rk[0]))} ${rk[2]}${vs(g(rk[0]), u(rk[0]))}`;
      if (g("permits_g5") != null) t += `, while housing permits are ${p1(g("permits_g5"))} vs 5 years earlier`;
      out.push(t + ".");
    } else gaps.push("rent trends");
    // risk
    const risk = [];
    if (g("unemp") != null) risk.push(`unemployment is ${g("unemp").toFixed(1)}%` + (u("unemp") != null ? ` (US ${u("unemp").toFixed(1)}%)` : ""));
    else if (d.level !== "place") gaps.push("unemployment");
    if (g("top_lq") != null && g("top_lq") >= 1.5) {
      const ind = ((d.metrics.top_lq.period || "").match(/: (.+?) \(/) || [])[1] || "one industry";
      risk.push(`jobs lean heavily on ${ind.toLowerCase()} (${g("top_lq").toFixed(1)}x the US share)`);
    }
    if (g("fed_jobs_share") != null && u("fed_jobs_share") != null && g("fed_jobs_share") >= 2 * u("fed_jobs_share"))
      risk.push(`federal government jobs are ${g("fed_jobs_share").toFixed(1)}% of all jobs, ${(g("fed_jobs_share") / u("fed_jobs_share")).toFixed(1)}x the US share`);
    if (risk.length) out.push("Risk: " + risk.join("; ") + ".");
    if (gaps.length) out.push(`Not available for ${name}: ${gaps.join(", ")}.`);
    if (d.level === "place") out.push("Jobs, unemployment, wages and permits are published for counties and metros, not towns: see the county column.");
    return out.slice(0, 5);
  }

  // ---------- one-line verdict per property type: fixed rules, inputs shown, never a recommendation
  const VERDICT = {
    Overview: ["pop_g5", "job_g1|job_g1_annual", "inc_g5_real", "unemp"],
    Office: ["office_jobs_g5", "qwi_office_hire_rate", "cbp_office_estabs_g5", "cmbs_office_occ"],
    "Medical office": ["health_jobs_g5", "age65_share", "cbp_med_estabs_g5", "pop_g5"],
    Retail: ["pop_g5", "inc_g5_real", "hh_g5", "retail_jobs_g5"],
    Industrial: ["industrial_jobs_g5", "pop_g5", "job_g1|job_g1_annual", "lfpr"],
    Multifamily: ["zori_g1|al_rent_g1", "rental_vacancy", "hh_g5", "permits_per_new_hh"],
  };
  const LENS_BETTER = { age65_share: 1, permits_per_new_hh: -1 }; // what helps this property type, where the general rule is neutral
  // value of k for a place, else from the next column that has it (towns borrow county figures); returns [value, from, period]
  function pickVal(d, k, backups) {
    for (const x of [d, ...(backups || [])]) {
      if (x && x.level !== "us" && x.metrics[k] && x.metrics[k].value != null) return [x.metrics[k].value, x === d ? "" : short(x), x.metrics[k].period];
    }
    return [null, "", ""];
  }
  function verdict(d, lensName, backups) {
    const keys = VERDICT[lensName] || VERDICT.Overview;
    const ins = [];
    let up = 0, down = 0, even = 0;
    for (const alt of keys) {
      // the place's own figure first, then the nearest column (county before metro), whichever measure it has
      const opts = alt.split("|");
      let k = null;
      for (const x of [d, ...(backups || [])]) { k = opts.find((o) => x.metrics[o] && x.metrics[o].value != null); if (k) break; }
      if (!k || !us || !meta.metrics[k]) continue;
      const [v, from] = pickVal(d, k, backups);
      const uv = (us.metrics[k] || {}).value;
      const b = LENS_BETTER[k] ?? meta.metrics[k].better ?? 0;
      const lab = meta.metrics[k].label.replace(/ \(.*?\)/g, "").replace(/^./, (c) => c.toLowerCase());
      let mark = "";
      if (uv != null && b) {
        const tol = ["%", "pts", "%/yr"].includes(unitOf(k)) ? 0.5 : 0.02 * Math.abs(uv);
        if (Math.abs(v - uv) > tol) { if ((v - uv) * b > 0) { up++; mark = "better"; } else { down++; mark = "weaker"; } }
        else { even++; mark = "in line"; }
      }
      ins.push(`${lab} ${fmt(k, v)}${uv != null ? " vs " + fmt(k, uv) + " US" : ""}${from ? " (" + from + ")" : ""}${mark ? ", " + mark : ""}`);
    }
    let word;
    if (up + down + even < 2) word = "not enough data for a read";
    else if (up >= 2 && down === 0) word = "stronger demand than the US";
    else if (down >= 2 && up === 0) word = "weaker demand than the US";
    else if (up > down) word = "mixed, leaning stronger than the US";
    else if (down > up) word = "mixed, leaning weaker than the US";
    else word = "mixed or in line with the US";
    return { text: `${lensName === "Overview" ? "Overall" : lensName}: ${word}.`, inputs: ins };
  }
  // the figures that matter for the selected property type, as plain sentences (towns borrow county figures, labelled)
  function lensLines(d, lensName, backups) {
    const keys = ((meta.lenses || {})[lensName] || {}).key || [];
    const out = [];
    for (const k of keys) {
      if (out.length >= 3) break;
      const [v, from, per] = pickVal(d, k, backups);
      if (v == null || !meta.metrics[k]) continue;
      const uv = us && us.metrics[k] ? us.metrics[k].value : null;
      out.push(`${meta.metrics[k].label}: ${fmt(k, v)}${uv != null ? " (US " + fmt(k, uv) + ")" : ""}${from ? ", from " + from : ""}, as of ${asOf(per)}.`);
    }
    return out;
  }
  function renderTakeaways() {
    const places = columns.filter((c) => c.level !== "us");
    const box = $("#takeaways");
    if (!places.length) { box.hidden = true; return; }
    box.hidden = false;
    $("#tk-title").textContent = places.length > 1 ? "Takeaways" : "Takeaways for " + short(places[0]);
    box.classList.toggle("multi", places.length > 1);
    $("#tk-list").replaceChildren(...places.map((d) => {
      const backups = d.level === "place" ? columns.filter((c) => c !== d && c.level !== "us" && c.level !== "place") : [];
      const vd = verdict(d, lens, backups);
      const lines = lens === "Overview" ? takeaways(d) : lensLines(d, lens, backups).concat(takeaways(d).slice(0, 2));
      return el("div", { class: "tk-one" },
        places.length > 1 ? el("h3", { text: short(d) }) : null,
        el("p", { class: "verdict" }, el("strong", { text: vd.text }), " ",
          el("span", { class: "muted small", text: vd.inputs.length ? "Inputs: " + vd.inputs.join("; ") + "." : "" })),
        el("ul", {}, ...lines.slice(0, 5).map((t) => el("li", { text: t }))));
    }));
    const down = new Set(meta.down || []);
    for (const c of columns) for (const s of Object.keys(c.failed || {})) down.add(s);
    $("#alert").hidden = !down.size;
    $("#alert").textContent = down.size ? `Some sources didn't load in the last refresh: ${[...down].join(", ")}. Their cells say "Source failed" or "Source down" instead of a number; the next weekly refresh retries them.` : "";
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
        const tag = { place: "Town", county: "County", micro: "Micro area", metro: "Metro" }[h.type] || "Area";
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
        ? (docs[0].level === "place"
          ? (docs.length > 1 ? `${placeName(hit.name)} is shown next to the ${docs.length > 2 ? "county and metro" : "county or metro"} it's in, because jobs and wage data are only published down to the county` : "")
          : `${placeName(hit.name)} is a town, so you see the ${docs.length > 1 ? "county and metro" : "area"} it's in`)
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
    const pd = columns[0];
    const pb = $("#peers");
    pb.hidden = !(pd && pd.peers && pd.peers.length && pd.peers.some((id) => !columns.some((c) => c.id === id)));
    if (!pb.hidden) pb.textContent = `Compare to 3 similar ${PEER_WORD[pd.peer] || "places"}`;
    $("#context").textContent = context;
    const chips = columns.map((c, i) => {
      const x = el("button", { type: "button", class: "x", "aria-label": "Remove " + c.name, text: "×" });
      x.addEventListener("click", () => { columns.splice(i, 1); if (!columns.length) context = ""; update(); });
      return el("span", { class: "chip" + (i === 0 ? " first" : "") }, el("span", { class: "tag", text: levelTag(c) }), el("span", { text: c.name.replace(/ (metro|micro) area$/i, ""), title: c.name }), x);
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
    { k: "jobs_k", sub: "job_g1", subl: "last 12 months (monthly survey)", sub2: "job_g1_annual", subl2: "latest full year (QCEW)", series: ["Nonfarm jobs", "Jobs (QCEW)"], label: "Nonfarm jobs" },
    { k: "office_jobs_g5", sub: "office_jobs_g1", subl: "last year", series: "Office-using jobs", label: "Office-using job growth since 2019", noUSsub: true },
    { k: "unemp", sub: "unemp_chg", subl: "vs a year earlier", series: "Unemployment rate", label: "Unemployment rate" },
    { k: "med_hhi", sub: "inc_g5_real", subl: "real, about 5 years", label: "Median household income" },
    { k: "zori", sub: "zori_g1", subl: "last 12 months", series: "zori", label: "Typical asking rent (Zillow)", alt: { k: "fmr_2br", sub: "fmr_g1", subl: "last year", series: "HUD Fair Market Rent", label: "HUD Fair Market Rent, 2-bed" } },
    { k: "zhvi", sub: "zhvi_g1", subl: "last 12 months", series: "zhvi", label: "Typical home value (Zillow)", alt: { k: "home_value", label: "Median home value (Census)" } },
    { k: "permits_units", sub: "permits_g5", subl: "vs 5 years earlier", series: "Housing units permitted", label: "Housing units permitted (last full year)" },
  ];
  function seriesFor(doc, name) {
    if (!name || !doc.series) return null;
    if (Array.isArray(name)) { for (const n of name) { const p = seriesFor(doc, n); if (p) return p; } return null; }
    const key = Object.keys(doc.series).find((s) => s.startsWith(name));
    const pts = key ? doc.series[key] : null;
    if (!pts || pts.length < 3) return null;
    const lastY = +String(pts[pts.length - 1][0]).slice(0, 4);
    const w = pts.filter((p) => +String(p[0]).slice(0, 4) >= lastY - 10);
    return w.length > 2 ? w : null;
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
  const SERIES_OF = { pop_k: "Population", pop_g5: "Population", pop_g10: "Population", jobs_k: ["Nonfarm jobs", "Jobs (QCEW)"], job_g1: ["Nonfarm jobs", "Jobs (QCEW)"], job_g5: ["Nonfarm jobs", "Jobs (QCEW)"],
    job_g10: ["Nonfarm jobs", "Jobs (QCEW)"], job_g1_annual: ["Nonfarm jobs", "Jobs (QCEW)"], job_cagr: ["Nonfarm jobs", "Jobs (QCEW)"],
    office_jobs_g5: "Office-using jobs", office_jobs_g1: "Office-using jobs", office_jobs_g10: "Office-using jobs", office_jobs_share: "Office-using jobs",
    health_jobs_g5: "Healthcare jobs", health_jobs_g1: "Healthcare jobs", health_jobs_g10: "Healthcare jobs", retail_jobs_g5: "Retail jobs",
    industrial_jobs_g5: "Industrial jobs", leisure_jobs_g5: "Leisure and hospitality jobs", estabs_g5: "Private establishments",
    permits_units: "Housing units permitted", permits_g5: "Housing units permitted", permits_g1: "Housing units permitted",
    bus_vac_rate: "Business address vacancy", bus_vac_chg: "Business address vacancy", al_rent_g1: "zori", unemp: "Unemployment rate", unemp_chg: "Unemployment rate", zori: "zori", zori_g1: "zori", zhvi: "zhvi", zhvi_g1: "zhvi",
    fmr_2br: "HUD Fair Market Rent", fmr_g1: "HUD Fair Market Rent", pcpi: "Per-capita personal income", pcpi_g5_real: "Per-capita personal income",
    hpi_g1: "House price index", hpi_cagr5: "House price index", list_price: "Median listing price", gdp_cagr5: "Real GDP", rf_price: "median sale price" };
  const sparkCap = (pts) => el("span", { class: "rk", text: `Trend ${String(pts[0][0]).slice(0, 4)} to ${String(pts[pts.length - 1][0]).slice(0, 7)}` });
  function lensCards(d0, keys, backups) {
    const cards = [];
    for (const k of keys) {
      let d = d0;
      if (!(d.metrics[k] && d.metrics[k].value != null)) d = (backups || []).find((x) => x.level !== "us" && x.metrics[k] && x.metrics[k].value != null);
      if (!d) continue;
      const v = d.metrics[k];
      const m = meta.metrics[k];
      if (!m) continue;
      const card = el("div", { class: "card", title: `${m.label}: ${v.period}. Source: ${v.source}` },
        el("span", { class: "lbl", text: m.label + (d !== d0 ? ` (${short(d)})` : "") }),
        el("span", { class: "val", text: fmt(k, v.value) }));
      const uv = us && us.metrics[k];
      if (uv && uv.value != null && d.level !== "us") card.append(el("span", { class: "cmp", text: "US: " + fmt(k, uv.value) }));
      const r = rankText(v, d);
      if (r) card.append(el("span", { class: "rk", text: "Ranks " + r }));
      card.append(el("span", { class: "rk", text: "As of " + asOf(v.period) }));
      const pts = seriesFor(d, SERIES_OF[k]);
      if (pts) card.append(spark(pts), sparkCap(pts));
      cards.push(card);
    }
    return cards;
  }
  // side-by-side snapshot when comparing: the key numbers as one table, every place a column
  function snapshot(keys) {
    const cols = [...columns, us].filter(Boolean);
    const rows = keys.filter((k) => meta.metrics[k] && cols.some((c) => c.metrics[k] && c.metrics[k].value != null)).map((k) => {
      const tr = el("tr", {}, el("th", { scope: "row", text: meta.metrics[k].label }));
      for (const c of cols) {
        const v = c.metrics[k], has = v && v.value != null;
        const j = has && c !== us && us ? judge(k, v.value, (us.metrics[k] || {}).value) : "";
        const dir = j ? (v.value > ((us.metrics[k] || {}).value ?? 0) ? " hi" : " lo") : "";
        const td = el("td", { class: "num" + (c === us ? " us" : "") + (j ? " " + j + dir : "") + (has ? "" : " blank"), text: has ? fmt(k, v.value) : "—" });
        td.title = has ? `${v.period} · ${v.source}` : "Not available for this place";
        tr.append(td);
      }
      return tr;
    });
    return el("div", { class: "sec snap" }, el("div", { class: "tablewrap" }, el("table", {},
      el("colgroup", {}, el("col", { class: "c-measure" }), ...cols.map(() => el("col", {}))),
      el("thead", {}, el("tr", {}, el("th", { text: "Measure" }), ...cols.map((c) => el("th", { class: "num" + (c === us ? " us" : ""), text: short(c) })))),
      el("tbody", {}, ...rows))));
  }
  const KEY_COMPARE = ["pop_k", "pop_g5", "pop_g10", "net_mig_per1k", "jobs_k", "job_g1", "job_g10", "office_jobs_g5", "unemp",
    "med_hhi", "inc_g5_real", "zori", "zori_g1", "zhvi", "zhvi_g1", "fmr_2br", "permits_units", "permits_g5", "rpp_all", "top_lq", "fed_jobs_share"];
  function renderCards() {
    const d = columns[0];
    const lensOn = lens !== "Overview" && meta.lenses && meta.lenses[lens];
    if (columns.length > 1) {
      // the key cards (with trend lines) for the first place, filling county-only figures from the next column, then the side-by-side table
      const keys = lensOn ? meta.lenses[lens].key : KEY_COMPARE;
      $("#key-title").textContent = (lensOn ? `What matters for ${lens.toLowerCase()} in ` : "Key numbers for ") + short(d);
      $("#cards").className = "";
      const grid = el("div", { class: "cards" }, ...(lensOn ? lensCards(d, meta.lenses[lens].key, columns.slice(1)) : keyCards(d, columns.slice(1))));
      $("#cards").replaceChildren(grid,
        el("h2", { class: "h-key", style: "margin-top:22px", text: lensOn ? `Side by side: what matters for ${lens.toLowerCase()}` : "Side by side" }),
        snapshot(keys));
      return;
    }
    $("#cards").className = "cards";
    $("#key-title").textContent = (lensOn ? `What matters for ${lens.toLowerCase()} in ` : "Key numbers for ") + short(d);
    $("#cards").replaceChildren(...(lensOn ? lensCards(d, meta.lenses[lens].key) : keyCards(d, [])));
  }
  // one card per key figure; when the place doesn't publish a figure (towns have no job data), take it from the next column and say so
  function keyCards(d0, backups) {
    const cards = [];
    for (let spec of KEY) {
      let d = d0;
      const has = (x, sp) => x.metrics[sp.k] && x.metrics[sp.k].value != null;
      if (!has(d, spec) && spec.alt && has(d, spec.alt)) spec = spec.alt;
      let from = "";
      if (!has(d, spec)) {
        const b = backups.find((x) => x.level !== "us" && (has(x, spec) || (spec.alt && has(x, spec.alt))));
        if (!b) continue;
        d = b;
        if (!has(d, spec)) spec = spec.alt;
        from = short(b);
      }
      const v = d.metrics[spec.k];
      const card = el("div", { class: "card", title: `${meta.metrics[spec.k].label}: ${v.period}. Source: ${v.source}` },
        el("span", { class: "lbl", text: spec.label + (from ? ` (${from})` : "") }),
        el("span", { class: "val", text: fmt(spec.k, v.value) }));
      if (spec.sub2 && !(d.metrics[spec.sub] && d.metrics[spec.sub].value != null) && d.metrics[spec.sub2]) spec = { ...spec, sub: spec.sub2, subl: spec.subl2 };
      const s = spec.sub && d.metrics[spec.sub];
      if (s && s.value != null) {
        const txt = spec.subPlain ? fmt(spec.sub, s.value, { signed: false }) : fmt(spec.sub, s.value, { signed: true });
        const cls = spec.subPlain || Math.abs(s.value) < 0.05 ? "" : s.value > 0 ? "up" : "down";
        card.append(el("span", { class: "sub" }, el("span", { class: cls, text: txt }), " " + spec.subl));
      }
      const uv = us && us.metrics[spec.k];
      if (uv && uv.value != null && d.level !== "us" && !["fed_lease_ksf", "pop_k", "jobs_k", "permits_units"].includes(spec.k)) {
        card.append(el("span", { class: "cmp", text: "US: " + fmt(spec.k, uv.value) }));
      } else if (spec.sub && us && us.metrics[spec.sub] && d.level !== "us") {
        card.append(el("span", { class: "cmp", text: "US: " + fmt(spec.sub, us.metrics[spec.sub].value, { signed: !spec.subPlain }) + " " + spec.subl }));
      }
      const r = rankText(v, d);
      if (r) card.append(el("span", { class: "rk", text: "Ranks " + r }));
      const pts = seriesFor(d, spec.series);
      if (pts) card.append(spark(pts), sparkCap(pts));
      cards.push(card);
    }
    return cards;
  }

  // ---------- tables
  // ---------- data section: subheadings inside long sections, and the filter bar
  const has = (...ks) => (k) => ks.includes(k);
  const pre = (...ps) => (k) => ps.some((p) => k.startsWith(p));
  const SUBGROUPS = [
    [/people/i, [["Population", (k) => /^pop_/.test(k)], ["Migration", (k) => /mig|^irs_/.test(k)], ["Households", pre("households", "hh_")],
      ["Age", pre("median_age", "age65")], ["Education", pre("ba_")]]],
    [/jobs/i, [["Total jobs", (k) => /^jobs_k$|^job_/.test(k)], ["Office-using jobs", (k) => /office|wfh/.test(k)], ["Healthcare", (k) => /health|cbp_med/.test(k)],
      ["Retail, industrial and leisure", pre("retail_", "industrial_", "leisure_")], ["Businesses and workforce", () => true]]],
    [/income/i, [["Household income", pre("med_hhi", "inc_")], ["Per-capita income", pre("pcpi")], ["Wages", pre("avg_pay")]]],
    [/rents/i, [["Asking rents (Zillow, Apartment List)", pre("zori", "al_rent")], ["HUD Fair Market Rents", pre("fmr_")],
      ["Census rents and affordability", pre("median_rent", "rent_")], ["Renters and vacancy", (k) => /renter|vacancy/.test(k)]]],
    [/home values/i, [["Home values", pre("zhvi", "home_value")], ["Price indexes (FHFA)", pre("hpi_")], ["Sales market (Redfin)", pre("rf_")],
      ["Listings (Realtor.com)", pre("list_price", "inventory")]]],
    [/^risk/i, [["Labor market", (k) => /unemp|job_g1_prior|job_accel|pop_accel/.test(k)], ["Concentration and federal reliance", (k) => /lq|fed_/.test(k)],
      ["Natural hazards", pre("nri_")]]],
  ];
  function groupRows(section, keys) {
    const spec = SUBGROUPS.find(([re]) => re.test(section));
    if (!spec || keys.length < 7) return [[null, keys]];
    const left = new Set(keys), out = [];
    for (const [name, test] of spec[1]) {
      const ks = keys.filter((k) => left.has(k) && test(k));
      ks.forEach((k) => left.delete(k));
      if (ks.length) out.push([name, ks]);
    }
    if (left.size) out.push(["Other", keys.filter((k) => left.has(k))]);
    return out;
  }
  const isChange = (k) => /_g\d|_chg|cagr|accel|_g$/.test(k) || /growth|change|momentum/i.test((meta.metrics[k] || {}).label || "");
  const dataFilter = { text: "", mode: "all" };
  const collapsed = new Set();
  function passFilter(k, cols) {
    const m = meta.metrics[k] || {};
    if (dataFilter.text) {
      const words = dataFilter.text.toLowerCase().split(/\s+/).filter(Boolean);
      const hay = (m.label + " " + k).toLowerCase();
      if (!words.every((w) => hay.includes(w))) return false;
    }
    if (dataFilter.mode === "have" && !columns.some((c) => c.metrics[k] && c.metrics[k].value != null)) return false;
    if (dataFilter.mode === "change" && !isChange(k)) return false;
    if (dataFilter.mode === "level" && isChange(k)) return false;
    if (dataFilter.mode === "better" && !columns.some((c) => c.metrics[k] && c.metrics[k].value != null && us && judge(k, c.metrics[k].value, (us.metrics[k] || {}).value) === "good")) return false;
    if (dataFilter.mode === "weaker" && !columns.some((c) => c.metrics[k] && c.metrics[k].value != null && us && judge(k, c.metrics[k].value, (us.metrics[k] || {}).value) === "bad")) return false;
    return true;
  }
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
      const present = keys.filter((k) => (cols.some((c) => c.metrics[k] && c.metrics[k].value != null)
        || columns.some((c) => missing(k, c).cls === "fail")) && passFilter(k, cols));
      const filtering = dataFilter.text || dataFilter.mode !== "all";
      if (!present.length) return;
      const id = "s" + si;
      const link = el("a", { href: "#" + id, text: section.replace("Market data from ", "") });
      link.addEventListener("click", () => { const d = document.getElementById(id); if (d) d.open = true; });
      nav.push(link);
      const head = el("tr", {}, el("th", { text: "Measure" }),
        ...cols.map((c) => el("th", { class: "num" + (c === us ? " us" : ""), text: short(c) })),
        single ? el("th", { class: "num", text: "vs US" }) : null,
        el("th", { text: "As of" }),
        el("th", { class: "src", text: "Source" }));
      const ncol = 1 + cols.length + (single ? 1 : 0) + 2;
      const rowFor = (k) => {
        const m = meta.metrics[k];
        const tr = el("tr", {}, el("th", { scope: "row", text: m.label }));
        for (const c of cols) {
          const v = c.metrics[k];
          const has = v && v.value != null;
          const miss = has ? null : missing(k, c);
          const j = has && c !== us && us ? judge(k, v.value, (us.metrics[k] || {}).value) : "";
          const dir = j ? (v.value > ((us.metrics[k] || {}).value ?? 0) ? " hi" : " lo") : "";
          const td = el("td", { class: "num" + (c === us ? " us" : "") + (has ? "" : " blank " + miss.cls) + (j ? " " + j : "") },
            has ? el("span", { class: "v" + dir, text: fmt(k, v.value) }) : miss.text);
          td.title = has ? `${v.period} · ${v.source}` + (j ? (j === "good" ? " · better than the US" : " · weaker than the US") : "") : miss.title;
          if (has && v.rank && c !== us) td.append(el("span", { class: "rk", text: `${ordinal(v.rank)} of ${v.of.toLocaleString("en-US")}` }));
          tr.append(td);
        }
        if (single) {
          const a = columns[0].metrics[k], u = us && us.metrics[k];
          const d = a && u ? vsUS(k, a.value, u.value) : null;
          const j = a && u ? judge(k, a.value, u.value) : "";
          tr.append(el("td", { class: "num vs " + (d ? (d.d > 0 ? "up" : d.d < 0 ? "down" : "") : "muted") + (j ? " " + j : ""), text: d ? d.text : "" }));
        }
        const first = cols.map((c) => c.metrics[k]).find((v) => v && v.value != null);
        tr.append(el("td", { class: "asof", title: first ? first.period : "", text: first ? asOf(first.period) : "" }));
        const src = el("td", { class: "src" },
          el("a", { href: (first && first.page) || m.page, target: "_blank", rel: "noopener noreferrer", text: m.source }));
        tr.append(src);
        return tr;
      };
      const rows = groupRows(section, present).flatMap(([name, ks]) => [
        ...(name ? [el("tr", { class: "subhead" }, el("th", { colspan: String(ncol), scope: "colgroup", text: name }))] : []),
        ...ks.map(rowFor)]);
      const det = el("details", { class: "sec", id }, el("summary", {}, el("h3", {}, section, el("span", { class: "count", text: ` ${present.length} measure${present.length === 1 ? "" : "s"}` }))));
      if (!collapsed.has(section) || filtering) det.open = true;
      det.addEventListener("toggle", () => { if (det.open) collapsed.delete(section); else collapsed.add(section); });
      secs.push(det);
      if (present.length) det.append(
        el("div", { class: "tablewrap" }, el("table", {},
          el("colgroup", {}, el("col", { class: "c-measure" }), ...cols.map(() => el("col", {})), single ? el("col", {}) : null, el("col", { class: "c-asof" }), el("col", { class: "c-src" })),
          el("thead", {}, head), el("tbody", {}, ...rows))));
    });
    // the largest securitized loans in the first location, under the CMBS section
    const lead = columns[0];
    const cmSec = secs.find((x) => /CMBS/.test(x.querySelector("h3").textContent));
    if (cmSec && lead.cmbs && lead.cmbs.length) {
      const pct = (x) => (x == null ? "—" : x.toFixed(0) + "%");
      const rows = lead.cmbs.map((p) => el("tr", {},
        el("th", { scope: "row" }, el("a", { href: p.url, target: "_blank", rel: "noopener noreferrer", text: p.name || "(unnamed)" }),
          el("span", { class: "rk", text: [p.city, p.type, p.tenant ? "largest tenant: " + p.tenant : ""].filter(Boolean).join(" · ") })),
        el("td", { class: "num", text: fmt("cmbs_bal", p.bal) }),
        el("td", { class: "num", text: pct(p.occ) }),
        el("td", { class: "num" + (p.dscr != null && p.dscr < 1 ? " bad" : ""), text: p.dscr == null ? "—" : p.dscr.toFixed(2) + "x" }),
        el("td", { class: /late|not paid/i.test(p.status) ? "bad" : "", text: p.status })));
      cmSec.append(el("h4", { class: "subhead", text: `Largest securitized loans in ${short(lead)}` }),
        el("div", { class: "tablewrap" }, el("table", { class: "loans" },
          el("colgroup", {}, el("col", { class: "c-prop" }), el("col", {}), el("col", {}), el("col", {}), el("col", {})),
          el("thead", {}, el("tr", {}, el("th", { text: "Property" }), el("th", { class: "num", text: "Loan balance" }),
            el("th", { class: "num", text: "Occupancy" }), el("th", { class: "num", text: "Debt coverage" }), el("th", { text: "Payment status" }))),
          el("tbody", {}, ...rows))),
        ...(lead.metrics.cmbs_dlq != null ? [] : [el("p", { class: "muted small pad", text: "Too few loans here for reliable percentages (fewer than 5 loans or under $25 million), so delinquency, debt coverage and occupancy shares are left out. The loans themselves are listed." })]),
        el("p", { class: "muted small pad", text: "From each trust's latest monthly SEC filing. Only loans sold into CMBS are public; bank, insurance-company and agency loans aren't included. Debt coverage under 1.0x means the property's income doesn't cover its loan payments." }));
    }
    // the largest recent sales from the state tax rolls (MD, NJ, DC), under the property records section
    const prSec = secs.find((x) => /property records/i.test(x.querySelector("h3").textContent));
    const sl = columns.find((c) => c.sales && c.sales.length);
    if (prSec && sl) {
      const rows = sl.sales.map((p) => el("tr", {},
        el("th", { scope: "row" }, el("span", { text: p.addr || "(no address)" }),
          el("span", { class: "rk", text: [p.city + ", " + p.st, p.type, p.yr ? "built " + p.yr : ""].filter(Boolean).join(" · ") })),
        el("td", { text: p.date }),
        el("td", { class: "num", text: fmt("prop_sales_vol", p.price) }),
        el("td", { class: "num", text: p.sf ? Math.round(p.sf).toLocaleString("en-US") : "—" }),
        el("td", { class: "num", text: p.psf ? "$" + p.psf.toLocaleString("en-US") : "—" })));
      prSec.append(el("h4", { class: "subhead", text: `Largest sales in the last 24 months: ${short(sl)}` }),
        el("div", { class: "tablewrap" }, el("table", { class: "loans" },
          el("colgroup", {}, el("col", { class: "c-prop" }), el("col", {}), el("col", {}), el("col", {}), el("col", {})),
          el("thead", {}, el("tr", {}, el("th", { text: "Property" }), el("th", { text: "Sale date" }), el("th", { class: "num", text: "Price" }),
            el("th", { class: "num", text: "Building sq ft" }), el("th", { class: "num", text: "Price / sq ft" }))),
          el("tbody", {}, ...rows))),
        el("p", { class: "muted small pad", text: "Recorded market sales from the state tax roll (Maryland SDAT, New Jersey MOD-IV, DC Office of Tax and Revenue). A sale of several parcels at one price is shown once. Building size is only on Maryland's roll. Owner names and deeds: SDAT Real Property Search (MD), the county tax board (NJ) or MyTax.DC.gov." }));
    }
    const py = columns.find((c) => c.psf_years && Object.keys(c.psf_years).length);
    if (prSec && py) {
      const years = [...new Set(Object.values(py.psf_years).flatMap((v) => Object.keys(v)))].sort().slice(-6);
      const rows = Object.entries(py.psf_years).map(([t, v]) => el("tr", {}, el("th", { scope: "row", text: t }),
        ...years.map((y) => el("td", { class: "num" + (!v[y] ? " blank" : v[y][1] < 5 ? " thin" : ""),
          title: v[y] ? `${v[y][1]} sales` + (v[y][1] < 5 ? " (fewer than 5: treat with caution)" : "") : "No year with at least 3 sales",
          text: v[y] ? `$${Math.round(v[y][0]).toLocaleString()} (${v[y][1]} sale${v[y][1] === 1 ? "" : "s"})` : "—" }))));
      prSec.append(el("h4", { class: "subhead", text: `Median sale price per square foot by year: ${short(py)} (Maryland)` }),
        el("div", { class: "tablewrap" }, el("table", { class: "loans" },
          el("thead", {}, el("tr", {}, el("th", { text: "Property type" }), ...years.map((y) => el("th", { class: "num", text: y })))),
          el("tbody", {}, ...rows))),
        el("p", { class: "muted small pad", text: "Market sales of buildings of 2,000+ sq ft; a year needs at least 3 sales to show, and figures from fewer than 5 sales are grayed out. The tax roll keeps each parcel's latest sale only, so older years undercount properties that have since resold." }));
    }
    $("#secnav").replaceChildren(...nav);
    const n = secs.reduce((a, x) => a + x.querySelectorAll("tbody tr:not(.subhead)").length, 0);
    $("#df-count").textContent = dataFilter.text || dataFilter.mode !== "all" ? `${secs.length ? n + " rows match" : "Nothing matches"}` : "";
    $("#sections").replaceChildren(...(secs.length ? secs : [el("p", { class: "muted small pad", text: "No measures match this filter. Clear it to see everything." })]));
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
  // Census (ACS) figures: towns only have the 5-year survey. When a page mixes 1-year and 5-year figures for the same
  // measure, every column switches to its 5-year figure (published beside the 1-year one) so the comparison is fair.
  function alignSurveys() {
    const docs = [...columns, us].filter(Boolean);
    for (const d of docs) if (d._m1) { d.metrics = d._m1; delete d._m1; }
    if (docs.length < 2) return;
    const swap = {};
    for (const k of Object.keys(meta.metrics)) {
      if ((meta.metrics[k] || {}).step !== "ACS") continue;
      const kinds = new Set(docs.map((d) => d.metrics[k] && d.metrics[k].value != null ? (/5-year/.test(d.metrics[k].period) ? 5 : 1) : 0).filter(Boolean));
      if (kinds.size > 1) swap[k] = true;
    }
    if (!Object.keys(swap).length) return;
    for (const d of docs) {
      const m = { ...d.metrics };
      for (const k of Object.keys(swap)) {
        const v5 = d.acs5 && d.acs5[k];
        if (v5) m[k] = { ...(d.metrics[k] || {}), value: v5.value, period: v5.period, rank: undefined, of: undefined };
        else if (m[k] && !/5-year/.test(m[k].period || "")) delete m[k];
      }
      d._m1 = d.metrics;
      d.metrics = m;
    }
  }
  function render() {
    alignSurveys();
    $("#home").hidden = columns.length > 0;
    $("#result").hidden = columns.length === 0;
    document.title = columns.length ? short(columns[0]) + " · Market lookup" : "Market lookup";
    if (!columns.length) return;
    renderHead();
    $("#stamp").textContent = `Data refreshed ${meta.built} UTC. Each figure shows the period it covers under "As of".`;
    renderLens();
    renderTakeaways();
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
  window.addEventListener("beforeprint", () => document.querySelectorAll("#sections details").forEach((d) => (d.open = true)));
  let dfTimer = null;
  $("#df-text").addEventListener("input", (e) => { clearTimeout(dfTimer); dfTimer = setTimeout(() => { dataFilter.text = e.target.value.trim(); renderSections(); }, 150); });
  $("#df-mode").addEventListener("change", (e) => { dataFilter.mode = e.target.value; renderSections(); });
  $("#df-clear").addEventListener("click", () => { dataFilter.text = ""; dataFilter.mode = "all"; $("#df-text").value = ""; $("#df-mode").value = "all"; renderSections(); });
  $("#df-collapse").addEventListener("click", () => document.querySelectorAll("#sections details").forEach((d) => (d.open = false)));
  $("#df-expand").addEventListener("click", () => document.querySelectorAll("#sections details").forEach((d) => (d.open = true)));
  $("#chart").addEventListener("click", () => { const b = $("#chartbox"); if (!b.hidden) { b.hidden = true; return; } drawChart(); b.scrollIntoView({ behavior: "smooth", block: "nearest" }); });
  $("#peers").addEventListener("click", () => {
    const d = columns[0];
    if (d && d.peers && d.peers.length) addIds(d.peers);
  });
  $("#copy").addEventListener("click", async (e) => {
    try { await navigator.clipboard.writeText(location.href); e.target.textContent = "Copied"; } catch (_) { e.target.textContent = "Copy failed"; }
    setTimeout(() => (e.target.textContent = "Copy link"), 1500);
  });
  $("#csv").addEventListener("click", () => {
    // Excel-friendly layout: one row per measure in page order, each place's number and its "As of" side by side,
    // numbers rounded but kept numeric (no $ or % signs inside cells) so they sort and chart in Excel
    const cols = [...columns, us].filter(Boolean);
    const DEC = { ratio: 2, $: 0, "$/month": 0, "$/sf": 0, count: 0, year: 0, days: 0, "thousand sq ft": 0 };
    const UNIT = { "%": "percent", "%/yr": "percent per year", pts: "percentage points", $: "dollars", "$/month": "dollars per month",
      thousands: "thousands", ratio: "ratio", count: "count", year: "year", "$/sf": "dollars per sq ft", days: "days", months: "months",
      "thousand sq ft": "thousand sq ft" };
    const num = (k, v) => {
      if (v == null || Number.isNaN(v)) return "";
      const d = DEC[(meta.metrics[k] || {}).unit] ?? 1;
      return Number(v.toFixed(d));
    };
    const rows = [["Market lookup export"], ["Places: " + cols.map(short).join("; ")],
      [`Data refreshed ${meta.built} UTC. Exported ${new Date().toISOString().slice(0, 10)}.`], [location.href], []];
    rows.push(["Section", "Measure", "Unit", ...cols.flatMap((c) => [short(c), short(c) + ": as of"]), "Source", "Source link"]);
    const done = new Set();
    const order = (meta.sections || []).map((sec) => [sec[0] ?? sec.name, sec[1] ?? sec.keys]);
    const rest = Object.keys(meta.metrics).filter((k) => !order.some(([, ks]) => (ks || []).includes(k)));
    for (const [secName, keys] of [...order, ["Other", rest]]) {
      for (const k of keys || []) {
        if (done.has(k) || !cols.some((c) => c.metrics[k] && c.metrics[k].value != null)) continue;
        done.add(k);
        const m = meta.metrics[k] || {};
        const first = cols.map((c) => c.metrics[k]).find((v) => v && v.value != null) || {};
        rows.push([secName, m.label || k, UNIT[m.unit] || m.unit || "",
          ...cols.flatMap((c) => { const v = c.metrics[k]; return v && v.value != null ? [num(k, v.value), v.period || ""] : ["", ""]; }),
          first.source || m.source || "", first.page || ""]);
      }
    }
    const loans = columns.flatMap((c) => (c.cmbs || []).map((p) => [short(c), p.name, p.city, p.type, Math.round(p.bal || 0),
      p.occ ?? "", p.dscr ?? "", p.status || "", p.trust || "", p.url || ""]));
    if (loans.length) {
      rows.push([], ["CMBS loans (SEC filings)"],
        ["Place", "Property", "City", "Type", "Balance (dollars)", "Occupancy (percent)", "DSCR", "Status", "Trust", "Filing link"], ...loans);
    }
    const sales = columns.flatMap((c) => (c.sales || []).map((p) => [short(c), p.date, p.addr, p.city, p.st, p.type, Math.round(p.price || 0),
      p.sf ?? "", p.psf ?? "", p.url || ""]));
    if (sales.length) {
      rows.push([], ["Largest property sales, last 24 months (state tax rolls)"],
        ["Place", "Sale date", "Address", "City", "State", "Type", "Price (dollars)", "Building sq ft", "Dollars per sq ft", "Record link"], ...sales);
    }
    const cell = (x) => (typeof x === "number" ? String(x) : `"${String(x ?? "").replace(/"/g, '""')}"`);
    const csv = "\ufeff" + rows.map((r) => r.map(cell).join(",")).join("\r\n");  // BOM so Excel reads accents and dashes
    const slug = cols.filter((c) => c !== us).map((c) => short(c).replace(/[^A-Za-z0-9]+/g, "_").replace(/^_|_$/g, "")).join("-") || "US";
    const a = el("a", { href: URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" })), download: `market_lookup_${slug}.csv` });
    document.body.append(a); a.click(); a.remove();
  });

  // ---------- chart generator: one measure over time, one line per place shown, optional index to 100
  const CHART_GROUPS = [
    { label: "Population", p: ["Population"], src: "Census Bureau population estimates" },
    { label: "Total jobs (thousands)", p: ["Nonfarm jobs", "Jobs (QCEW)"], src: "BLS (monthly survey for metros and the US, QCEW for counties)" },
    { label: "Office-using jobs (thousands)", p: ["Office-using jobs"], src: "BLS QCEW" },
    { label: "Healthcare jobs (thousands)", p: ["Healthcare jobs"], src: "BLS QCEW" },
    { label: "Retail jobs (thousands)", p: ["Retail jobs"], src: "BLS QCEW" },
    { label: "Industrial jobs (thousands)", p: ["Industrial jobs"], src: "BLS QCEW" },
    { label: "Leisure and hospitality jobs (thousands)", p: ["Leisure and hospitality jobs"], src: "BLS QCEW" },
    { label: "Private establishments", p: ["Private establishments"], src: "BLS QCEW" },
    { level: true, label: "Unemployment rate (%, annual average)", p: ["Unemployment rate"], src: "BLS LAUS" },
    { level: true, label: "Typical asking rent (Zillow, $/month)", p: ["zori"], src: "Zillow Research (ZORI)" },
    { level: true, label: "Typical home value (Zillow, $)", p: ["zhvi"], src: "Zillow Research (ZHVI)" },
    { level: true, label: "HUD Fair Market Rent, 2-bed ($/month)", p: ["HUD Fair Market Rent"], src: "HUD" },
    { level: true, label: "Per-capita personal income ($)", p: ["Per-capita personal income"], src: "BEA" },
    { label: "Real GDP", p: ["Real GDP"], src: "BEA" },
    { label: "House price index (FHFA)", p: ["House price index"], src: "FHFA via FRED" },
    { label: "Housing units permitted", p: ["Housing units permitted"], src: "Census Building Permits Survey" },
    { level: true, label: "Median sale price (Redfin, $)", p: ["median sale price"], src: "Redfin Data Center" },
  ];
  const CHART_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
  const toX = (d) => { const t = String(d); const y = +t.slice(0, 4), m = t.length >= 7 ? +t.slice(5, 7) : 7; return y + (m - 1) / 12; };
  const compact = (v) => { const a = Math.abs(v); return a >= 1e9 ? (v / 1e9).toFixed(1) + "B" : a >= 1e6 ? (v / 1e6).toFixed(1) + "M" : a >= 1e4 ? Math.round(v / 1e3) + "K" : a >= 100 ? Math.round(v).toLocaleString("en-US") : v.toFixed(1); };
  let chartState = { group: null, index: false };
  function chartSeries(group) {
    const cols = [...columns, us].filter(Boolean);
    return cols.map((c) => {
      let pts = null, name = null;
      for (const pre of group.p) {
        const key = c.series && Object.keys(c.series).find((k) => k.startsWith(pre));
        if (key && c.series[key].length >= 3) { pts = c.series[key]; name = key; break; }
      }
      return pts ? { doc: c, label: c === us ? "US" : short(c), pts: pts.map(([d, v]) => [toX(d), +v, String(d)]).filter((p) => !Number.isNaN(p[1])), key: name } : null;
    }).filter(Boolean);
  }
  function drawChart() {
    const box = $("#chartbox");
    const groups = CHART_GROUPS.filter((g) => chartSeries(g).length);
    if (!groups.length) { box.replaceChildren(el("p", { class: "muted small", text: "None of these places has a history to chart." })); return; }
    if (!chartState.group || !groups.includes(chartState.group)) { chartState.group = groups[0]; chartState.index = !groups[0].level; }
    const g = chartState.group;
    let series = chartSeries(g);
    // index to 100: every line divided by its value in the first year all lines share
    let baseX = null;
    if (chartState.index) {
      const starts = series.map((s) => s.pts[0][0]);
      const common = Math.max(...starts.map(Math.floor));
      baseX = common;
      series = series.map((s) => {
        const b = s.pts.find((p) => Math.floor(p[0]) >= common) || s.pts[0];
        return { ...s, pts: s.pts.filter((p) => p[0] >= b[0]).map((p) => [p[0], (p[1] / b[1]) * 100, p[2]]) };
      });
    }
    const W = 760, H = 340, L = 58, T = 16, B = 34, R = 24 + 7 * Math.max(...series.map((s) => s.label.length + 6));
    const xs = series.flatMap((s) => s.pts.map((p) => p[0])), ys = series.flatMap((s) => s.pts.map((p) => p[1]));
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    let y0 = Math.min(...ys), y1 = Math.max(...ys);
    const pad = (y1 - y0 || Math.abs(y1) || 1) * 0.08; y0 -= pad; y1 += pad;
    const step = (() => { const raw = (y1 - y0) / 5, m = 10 ** Math.floor(Math.log10(raw)); return [1, 2, 2.5, 5, 10].map((k) => k * m).find((k) => raw <= k); })();
    const X = (v) => L + ((v - x0) / (x1 - x0 || 1)) * (W - L - R), Y = (v) => T + (1 - (v - y0) / (y1 - y0)) * (H - T - B);
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, width: "100%", role: "img", "aria-label": `${g.label} over time for ${series.map((s) => s.label).join(", ")}`, style: "background:#fff;font-family:Inter,system-ui,sans-serif" });
    for (let v = Math.ceil(y0 / step) * step; v <= y1; v += step) {
      svg.append(svgEl("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), stroke: "#e7e7e7", "stroke-width": 1 }));
      const t = svgEl("text", { x: L - 8, y: Y(v) + 4, "text-anchor": "end", "font-size": 11, fill: "#666666" }); t.textContent = chartState.index ? Math.round(v) : compact(v); svg.append(t);
    }
    const yrStep = x1 - x0 > 12 ? 2 : 1;
    for (let yr = Math.ceil(x0); yr <= Math.floor(x1); yr += yrStep) {
      const t = svgEl("text", { x: X(yr), y: H - B + 18, "text-anchor": "middle", "font-size": 11, fill: "#666666" }); t.textContent = yr; svg.append(t);
    }
    svg.append(svgEl("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, stroke: "#cccccc" }));
    if (chartState.index) svg.append(svgEl("line", { x1: L, x2: W - R, y1: Y(100), y2: Y(100), stroke: "#999999", "stroke-dasharray": "3 3" }));
    const ends = [];
    series.forEach((s, i) => {
      const isUS = s.doc === us, color = isUS ? "#666666" : CHART_COLORS[Math.max(0, columns.indexOf(s.doc)) % CHART_COLORS.length];
      s.color = color;
      svg.append(svgEl("path", { d: s.pts.map((p, j) => (j ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(p[1]).toFixed(1)).join(" "), fill: "none", stroke: color, "stroke-width": 2, "stroke-dasharray": isUS ? "6 4" : "", "stroke-linejoin": "round", "stroke-linecap": "round" }));
      const lp = s.pts[s.pts.length - 1];
      svg.append(svgEl("circle", { cx: X(lp[0]), cy: Y(lp[1]), r: 4, fill: color, stroke: "#fff", "stroke-width": 2 }));
      ends.push({ y: Y(lp[1]), s, lp });
    });
    ends.sort((a, b) => a.y - b.y);  // direct labels at line ends, nudged apart so they never overlap
    for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 14) ends[i].y = ends[i - 1].y + 14;
    for (const e of ends) {
      const t = svgEl("text", { x: W - R + 10, y: e.y + 4, "font-size": 12, fill: "#191919" });
      t.textContent = `${e.s.label}: ${chartState.index ? e.lp[1].toFixed(1) : compact(e.lp[1])}`; svg.append(t);
    }
    // hover: vertical guide and the value of every line in that year
    const guide = svgEl("line", { y1: T, y2: H - B, stroke: "#999", visibility: "hidden" }); svg.append(guide);
    const hit = svgEl("rect", { x: L, y: T, width: W - L - R, height: H - T - B, fill: "transparent" }); svg.append(hit);
    hit.addEventListener("mousemove", (ev) => {
      const r = svg.getBoundingClientRect(), xv = x0 + ((ev.clientX - r.left) / r.width * W - L) / (W - L - R) * (x1 - x0);
      guide.setAttribute("x1", X(xv)); guide.setAttribute("x2", X(xv)); guide.setAttribute("visibility", "visible");
      const lines = series.map((s) => { const p = s.pts.reduce((a, b) => (Math.abs(b[0] - xv) < Math.abs(a[0] - xv) ? b : a)); return `${s.label} (${p[2].slice(0, 7)}): ${chartState.index ? p[1].toFixed(1) : compact(p[1])}`; });
      showTip(lines.join("\n"), ev.clientX, ev.clientY);
    });
    hit.addEventListener("mouseleave", () => { guide.setAttribute("visibility", "hidden"); hideTip(); });
    const pick = el("select", { "aria-label": "Measure" }, ...groups.map((x, i) => { const o = el("option", { value: String(i), text: x.label }); if (x === g) o.selected = true; return o; }));
    pick.addEventListener("change", () => { chartState.group = groups[+pick.value]; chartState.index = !chartState.group.level; drawChart(); });
    const idx = el("input", { type: "checkbox" }); idx.checked = chartState.index;
    idx.addEventListener("change", () => { chartState.index = idx.checked; drawChart(); });
    const png = el("button", { type: "button", text: "Download PNG" });
    png.addEventListener("click", () => {
      const cap = svg.cloneNode(true); cap.setAttribute("width", W); cap.setAttribute("height", H + 46); cap.setAttribute("viewBox", `0 0 ${W} ${H + 46}`);
      cap.querySelector("rect[fill=transparent]")?.remove();
      const words = caption.textContent.split(" "), lines = [""];
      for (const w of words) { if ((lines[lines.length - 1] + " " + w).length > 115) lines.push(w); else lines[lines.length - 1] += (lines[lines.length - 1] ? " " : "") + w; }
      lines.slice(0, 3).forEach((ln, i) => { const t1 = svgEl("text", { x: 10, y: H + 6 + i * 14, "font-size": 11, fill: "#666666" }); t1.textContent = ln; cap.append(t1); });
      const img = new Image(), c = document.createElement("canvas"); c.width = W * 2; c.height = (H + 46) * 2;
      img.onload = () => { const x = c.getContext("2d"); x.fillStyle = "#fff"; x.fillRect(0, 0, c.width, c.height); x.drawImage(img, 0, 0, c.width, c.height);
        const a = el("a", { href: c.toDataURL("image/png"), download: `chart_${g.label.replace(/\W+/g, "_")}.png` }); document.body.append(a); a.click(); a.remove(); };
      img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(cap));
    });
    const copy = el("button", { type: "button", text: "Copy data" });
    copy.addEventListener("click", async () => {
      const dates = [...new Set(series.flatMap((s) => s.pts.map((p) => p[2])))].sort();
      const rows = [["Period", ...series.map((s) => s.label)], ...dates.map((d) => [d, ...series.map((s) => { const p = s.pts.find((q) => q[2] === d); return p ? +p[1].toFixed(3) : ""; })])];
      try { await navigator.clipboard.writeText(rows.map((r) => r.join("\t")).join("\n")); copy.textContent = "Copied: paste into Excel"; } catch (_) { copy.textContent = "Copy failed"; }
      setTimeout(() => (copy.textContent = "Copy data"), 2000);
    });
    const close = el("button", { type: "button", text: "Close" });
    close.addEventListener("click", () => { box.hidden = true; box.replaceChildren(); });
    const span = series.map((s) => s.pts[0][2].slice(0, 7)).sort()[0] + " to " + series.map((s) => s.pts[s.pts.length - 1][2].slice(0, 7)).sort().pop();
    const caption = el("p", { class: "muted small", text: `${g.label}${chartState.index ? `, indexed to 100 in ${Math.floor(baseX)}` : ""}. ${span}. Source: ${g.src}. US shown dashed. Annual series are plotted at mid-year.` });
    box.hidden = false;
    box.replaceChildren(
      el("div", { class: "chart-controls" }, el("label", {}, "Measure ", pick), el("label", { class: "toggle", title: "Counts like population and jobs start indexed, so places of different sizes share one scale" }, idx, " Index to 100 (compare growth, not size)"), png, copy, close),
      el("div", { class: "chart-wrap" }, svg), caption);
  }

  // ---------- statewide screener: rank every town, county or metro in a state for a property type
  const STATE_NAME = { AL: "Alabama", AK: "Alaska", AZ: "Arizona", AR: "Arkansas", CA: "California", CO: "Colorado", CT: "Connecticut",
    DE: "Delaware", DC: "District of Columbia", FL: "Florida", GA: "Georgia", HI: "Hawaii", ID: "Idaho", IL: "Illinois", IN: "Indiana",
    IA: "Iowa", KS: "Kansas", KY: "Kentucky", LA: "Louisiana", ME: "Maine", MD: "Maryland", MA: "Massachusetts", MI: "Michigan",
    MN: "Minnesota", MS: "Mississippi", MO: "Missouri", MT: "Montana", NE: "Nebraska", NV: "Nevada", NH: "New Hampshire", NJ: "New Jersey",
    NM: "New Mexico", NY: "New York", NC: "North Carolina", ND: "North Dakota", OH: "Ohio", OK: "Oklahoma", OR: "Oregon", PA: "Pennsylvania",
    RI: "Rhode Island", SC: "South Carolina", SD: "South Dakota", TN: "Tennessee", TX: "Texas", UT: "Utah", VT: "Vermont", VA: "Virginia",
    WA: "Washington", WV: "West Virginia", WI: "Wisconsin", WY: "Wyoming", PR: "Puerto Rico" };
  const SC_LEVEL_WORD = { place: "towns", county: "counties", cbsa: "metros", micro: "micro areas" };
  function screenScore(rows, type) {
    const dirOf = (k) => LENS_BETTER[k] ?? (meta.metrics[k] || {}).better ?? 0;
    let keys = (meta.lenses[type] || {}).key || [];
    const cover = (k) => rows.filter((r) => r.m[k] != null).length;
    if (keys.includes("job_g1") && keys.includes("job_g1_annual")) keys = keys.filter((k) => k !== (cover("job_g1") >= cover("job_g1_annual") ? "job_g1_annual" : "job_g1"));
    keys = keys.filter((k) => dirOf(k) && meta.metrics[k] && cover(k) >= Math.max(3, rows.length * 0.5)).slice(0, 6);
    const pct = {};
    for (const k of keys) {
      const vals = rows.map((r) => r.m[k]).filter((v) => v != null).sort((a, b) => a - b);
      const n = vals.length;
      pct[k] = (v) => {
        let lo = 0; while (lo < n && vals[lo] < v) lo++;
        let hi = lo; while (hi < n && vals[hi] === v) hi++;
        const p = n > 1 ? ((lo + hi - 1) / 2) / (n - 1) : 0.5;  // ties share the middle position
        return dirOf(k) > 0 ? p : 1 - p;
      };
    }
    const need = Math.max(2, Math.ceil(keys.length / 2));
    const scored = rows.map((r) => {
      const ps = keys.filter((k) => r.m[k] != null).map((k) => pct[k](r.m[k]));
      return { r, n: ps.length, score: ps.length >= need ? (ps.reduce((a, b) => a + b, 0) / ps.length) * 100 : null };
    });
    scored.sort((a, b) => (b.score ?? -1) - (a.score ?? -1) || (b.r.m.pop_k || 0) - (a.r.m.pop_k || 0));
    return { keys, scored, need, dirOf };
  }
  async function openIds(ids) {
    const docs = (await Promise.all(ids.map((id) => DataAPI.location(id).catch(() => null)))).filter(Boolean);
    if (!docs.length) return;
    columns = docs; context = "";
    update(); window.scrollTo({ top: 0 });
  }
  async function initScreener() {
    const box = $("#screener");
    if (!box || !DataAPI.screen) return;
    let idx;
    try { idx = await DataAPI.screen(""); } catch (_) { box.hidden = true; return; }
    $("#sc-state").append(...Object.keys(idx).filter((st) => STATE_NAME[st]).sort((a, b) => STATE_NAME[a].localeCompare(STATE_NAME[b]))
      .map((st) => el("option", { value: st, text: STATE_NAME[st] })));
    $("#sc-type").append(...Object.keys(meta.lenses || {}).map((t) => el("option", { value: t, text: t })));
    try { const saved = JSON.parse(localStorage.getItem("screen") || "{}"); for (const [id, v] of Object.entries(saved)) { const x = $("#" + id); if (x && v) x.value = v; } } catch (_) {}
    if (lens !== "Overview" && (meta.lenses || {})[lens] && !localStorage.getItem("screen")) $("#sc-type").value = lens;
    $("#sc-go").addEventListener("click", runScreen);
  }
  async function runScreen() {
    const st = $("#sc-state").value, type = $("#sc-type").value, level = $("#sc-level").value, min = +$("#sc-min").value;
    const out = $("#sc-out");
    if (!st) { out.replaceChildren(el("p", { class: "muted small", text: "Choose a state first." })); return; }
    try { localStorage.setItem("screen", JSON.stringify({ "sc-state": st, "sc-type": type, "sc-level": level, "sc-min": String(min) })); } catch (_) {}
    out.replaceChildren(el("p", { class: "muted small", text: "Loading…" }));
    let data;
    try { data = await DataAPI.screen(st); } catch (_) { out.replaceChildren(el("p", { class: "muted small", text: "No screening data for this state in this build." })); return; }
    const rows = data.rows.filter((r) => r.l === level && (r.m.pop_k || 0) >= min);
    const word = SC_LEVEL_WORD[level];
    if (rows.length < 3) { out.replaceChildren(el("p", { class: "muted small", text: `Only ${rows.length} ${word} in ${STATE_NAME[st]} match. Lower the minimum population or pick another level.` })); return; }
    const { keys, scored, need, dirOf } = screenScore(rows, type);
    if (!keys.length) { out.replaceChildren(el("p", { class: "muted small", text: `Not enough ${type.toLowerCase()} figures for ${word} here. Try counties or metros.` })); return; }
    const show = keys.slice(0, 4);
    let limit = 25;
    const draw = () => {
      const body = scored.slice(0, limit).map((x, i) => {
        const open = el("button", { type: "button", class: "open", text: "Open" });
        open.addEventListener("click", () => openIds(x.r.go));
        return el("tr", {},
          el("td", { class: "num", text: x.score == null ? "—" : String(i + 1) }),
          el("th", { scope: "row", text: x.r.n.replace(/ (metro|micro) area$/i, "").replace(/, [A-Z]{2}$/, "") }),
          el("td", { class: "num", text: x.r.m.pop_k != null ? fmt("pop_k", x.r.m.pop_k) : "—" }),
          el("td", { class: "num fit", title: `Based on ${x.n} of ${keys.length} measures` },
            x.score == null ? "too little data" : String(Math.round(x.score)), x.score == null ? "" : el("span", { class: "bar", style: `width:${Math.round(x.score / 2)}px` })),
          ...show.map((k) => {
            const b = (x.r.b || []).includes(k);
            return el("td", { class: "num" + (b ? " borrow" : ""), title: b ? "County figure (not published for towns)" : "", text: fmt(k, x.r.m[k]) });
          }),
          el("td", {}, open));
      });
      const more = scored.length > limit ? el("button", { type: "button", text: `Show all ${scored.length}` }) : "";
      if (more) more.addEventListener("click", () => { limit = scored.length; draw(); });
      const dl = el("button", { type: "button", text: "Download this list (CSV)" });
      dl.addEventListener("click", () => {
        const lines = [[`${type} fit: ${word} in ${STATE_NAME[st]}, data refreshed ${meta.built} UTC`], [],
          ["Rank", "Place", "Population (thousands)", "Fit score (0-100)", "Measures used", ...keys.map((k) => meta.metrics[k].label)],
          ...scored.map((x, i) => [x.score == null ? "" : i + 1, x.r.n, x.r.m.pop_k ?? "", x.score == null ? "" : Math.round(x.score), x.n,
            ...keys.map((k) => (x.r.m[k] ?? "") + ((x.r.b || []).includes(k) ? " (county)" : ""))])];
        const csv = "\ufeff" + lines.map((r) => r.map((v) => (typeof v === "number" ? String(v) : `"${String(v).replace(/"/g, '""')}"`)).join(",")).join("\r\n");
        const a = el("a", { href: URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" })), download: `screen_${st}_${type.replace(/\W+/g, "_")}_${word}.csv` });
        document.body.append(a); a.click(); a.remove();
      });
      out.replaceChildren(
        el("p", { class: "small", text: `${scored.length} ${word} in ${STATE_NAME[st]}${min ? ` with ${min},000+ residents` : ""}, ranked for ${type.toLowerCase()}.` }),
        el("div", { class: "tablewrap" }, el("table", { class: "loans screen" },
          el("thead", {}, el("tr", {}, el("th", { class: "num", text: "#" }), el("th", { text: "Place" }), el("th", { class: "num", text: "Population" }),
            el("th", { class: "num", text: "Fit (0-100)" }), ...show.map((k) => el("th", { class: "num", text: meta.metrics[k].label, title: meta.metrics[k].label })), el("th", { text: "" }))),
          el("tbody", {}, ...body))),
        el("div", { class: "sc-controls" }, more, dl),
        el("p", { class: "muted small", text: `Fit is the average of where each place falls within this list (0 = weakest, 100 = strongest) on: ${keys.map((k) => `${meta.metrics[k].label} (${dirOf(k) > 0 ? "higher is better" : "lower is better"})`).join("; ")}. A place needs at least ${need} of these to get a score. Towns use their county's figure where the town has none (shown in italics), so towns in one county differ only on town-level figures. Rule-based screen, not a recommendation: it ranks only within this list, and the figures' periods are on each place's page.` }));
    };
    draw();
  }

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
    DataAPI.preload && DataAPI.preload();
    $("#blindlist").replaceChildren(...meta.blind_spots.map((b) => typeof b === "string" ? el("li", { text: b })
      : el("li", {}, el("strong", { text: b.item }), el("span", { class: "where", text: "Where to get it: " + b.where }))));
    for (const ex of ["Annapolis, MD", "Towson, MD", "Raleigh, NC", "Charleston, SC", "Trenton, NJ"]) {
      const b = el("button", { type: "button", text: ex });
      b.addEventListener("click", async () => {
        const hits = await runSearch(ex);
        if (hits.length) pick(hits[0], false);
        else { b.disabled = true; b.title = "Not in this build"; }
      });
      $("#examples").append(b);
    }
    initScreener();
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
