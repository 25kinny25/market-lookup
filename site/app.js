(function () {
  const $ = (s) => document.querySelector(s);
  const q = $("#q"), list = $("#suggest"), tip = $("#tip");
  let columns = []; // location documents shown as columns; the US is always added last
  let meta = null, us = null, timer = null, active = -1, context = "";
  let lens = "Overview";
  let sourceList = null; // data/sources.json: the source manifest with this build's status
  const PEER_WORD = { metro: "metros", micro: "micro areas", county: "counties", place: "towns", zcta: "ZIPs" };
  const small = (d) => !!d && (d.level === "place" || d.level === "zcta"); // towns and ZIPs borrow county figures
  const ordinal = (n) => n + (["th", "st", "nd", "rd"][(n % 100 > 10 && n % 100 < 14) ? 0 : (n % 10 < 4 ? n % 10 : 0)] || "th");
  const rankText = (v, doc) => (v && v.rank ? `${ordinal(v.rank)} of ${v.of.toLocaleString("en-US")} ${PEER_WORD[doc.peer] || ""}`.trim() : "");
  // a figure whose newest period ended two or more calendar years ago is labelled "lagged" (the source publishes late)
  const lagged = (p) => {
    const ys = String(p || "").match(/(19|20)\d\d/g);
    const now = meta && meta.built ? +meta.built.slice(0, 4) : new Date().getFullYear();
    return ys ? Math.max(...ys.map(Number)) <= now - 2 : false;
  };
  const asOf = (p) => {
    if (!p) return "";
    let t = p.split(" (")[0].replace(/ annual( averages?| average)?,.*$/, " annual").replace(/, (information|manufacturing|NAICS|private).*$/i, "");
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
  const levelTag = (d) => (d.level === "cbsa" ? (/micro/i.test(d.name) ? "Micro area" : "Metro") : d.level === "county" ? "County" : d.level === "place" ? "Town" : d.level === "zcta" ? "ZIP" : "");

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
      case "thousands": case "thousand": return v >= 1000 ? (v / 1000).toFixed(2) + "M" : n1(v) + "K";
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
    if (doc.suppressed && doc.suppressed[k]) return { cls: "supp", text: /incomplete reporting/.test(doc.suppressed[k]) ? "Not reliable (incomplete reporting)" : "Not reliable", title: doc.suppressed[k] + ". Shown blank instead of a misleading number." };
    const f = doc.failed || {};
    const hit = Object.keys(f).find((s) => step && s.includes(step));
    if (hit) return { cls: "fail", text: "Source failed", title: `${step} failed for this place in the last refresh: ${f[hit]}` };
    if (step && (meta.down || []).includes(step)) return { cls: "fail", text: "Source down", title: `${step} returned no data in the last refresh. It will retry at the next weekly refresh.` };
    if (small(doc)) return { cls: "", text: "—", title: "Published only for counties and metros. See the county column for this figure." };
    return { cls: "", text: "—", title: "Not published for this geography (or suppressed for privacy)" };
  }

  // the same status words on the page, in the CSV, the one-pager and the chart
  const isCached = (v) => !!(v && v.status === "cached");
  const cachedTitle = (v) => `Cached: the source failed in the last refresh, so this figure is kept from the build of ${String(v.cached_since || "").slice(0, 10)}`;
  function statusText(k, doc) {
    const v = doc && doc.metrics[k];
    if (v && v.value != null) return isCached(v) ? "Cached" : "";
    const m = missing(k, doc);
    return m.text !== "—" ? m.text : small(doc) ? "Not published for ZIPs or towns (see county)" : "Not published";
  }
  // newest year in a period label; a verdict whose inputs are 2+ years apart gets a vintage-gap warning
  const yearOf = (p) => { const ys = String(p || "").match(/(19|20)\d\d/g); return ys ? Math.max(...ys.map(Number)) : null; };
  function vintageGap(periods) {
    const ys = periods.map(yearOf).filter((y) => y != null);
    if (ys.length < 2) return "";
    const lo = Math.min(...ys), hi = Math.max(...ys);
    return hi - lo >= 3 ? `These inputs run from ${lo} to ${hi}, so older figures may not reflect current conditions.` : "";
  }
  // how a ZIP maps to its county, on the scorecard, in the CSV and on the one-pager
  const geoBasis = (d) => {
    const g = d && d.geo_basis;
    if (!g) return "";
    return `${short(d)} is ${g.share}% in ${g.county_name} (by ${g.how})${g.others && g.others.length ? "; also in " + g.others.map((o) => `${o[1]} (${o[2]}%)`).join(", ") : ""}. Inputs not published for ZIP codes use ${g.county_name} figures and are labelled where used.`;
  };
  // what free public data can't stand in for, by property type
  const PROXY = {
    Office: "Not an underwriting proxy: nothing here measures office vacancy (direct or sublease), asking rents, concessions or building class. Use broker reports or CoStar for those.",
    "Medical office": "Not an underwriting proxy: no medical office vacancy, rents or health-system leasing here; health jobs and an older population are demand signals only.",
    Retail: "Not an underwriting proxy: nothing here on co-tenancy, anchor health, tenant sales per square foot or trade-area overlap.",
    Industrial: "Not an underwriting proxy: nothing here on clear heights, loading, power, drayage distance to ports or rail, or industrial vacancy.",
    Multifamily: "Not an underwriting proxy: rents here are area-wide asking-rent indices, not a property's rent roll, concessions or unit mix.",
  };

  // ---------- takeaways: plain sentences built only from the numbers on the page
  function takeaways(d) {
    const g = (k) => (d.metrics[k] && d.metrics[k].value != null ? d.metrics[k].value : null);
    const u = (k) => (us && us.metrics[k] && us.metrics[k].value != null ? us.metrics[k].value : null);
    const p1 = (x) => (x > 0 ? "+" : "") + (Math.abs(x) < 0.05 ? 0 : x).toFixed(1) + "%";
    const pace = (a, b, tol) => (b == null ? "" : Math.abs(a - b) < tol ? "in line with the US" : a > b ? "faster than the US" : "slower than the US");
    const vs = (a, b, tol = 0.5) => (b == null ? "" : ` vs ${p1(b)} nationally (${pace(a, b, tol)})`);
    const name = short(d), out = [], gaps = [];
    // demand: people
    if (g("pop_g5") != null || g("pop_g5_acs") != null) {
      const pk = g("pop_g5") != null ? "pop_g5" : "pop_g5_acs";
      let t = pk === "pop_g5" ? `Population changed ${p1(g(pk))} over 5 years (Census estimates)${vs(g(pk), u(pk))}`
        : `Population changed ${p1(g(pk))} between Census surveys about 5 years apart (${d.metrics[pk].period})${vs(g(pk), u(pk))}`;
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
    } else if (!small(d)) gaps.push("job growth");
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
    else if (!small(d)) gaps.push("unemployment");
    if (g("top_lq") != null && g("top_lq") >= 1.5) {
      const ind = ((d.metrics.top_lq.period || "").match(/: (.+?) \(/) || [])[1] || "one industry";
      risk.push(`jobs lean heavily on ${ind.toLowerCase()} (${g("top_lq").toFixed(1)}x the US share)`);
    }
    if (g("fed_jobs_share") != null && u("fed_jobs_share") != null && g("fed_jobs_share") >= 2 * u("fed_jobs_share"))
      risk.push(`federal government jobs are ${g("fed_jobs_share").toFixed(1)}% of all jobs, ${(g("fed_jobs_share") / u("fed_jobs_share")).toFixed(1)}x the US share`);
    if (risk.length) out.push("Risk: " + risk.join("; ") + ".");
    if (gaps.length) out.push(`Not available for ${name}: ${gaps.join(", ")}.`);
    if (small(d)) out.push(`Jobs, unemployment, wages and permits are published for counties and metros, not ${d.level === "zcta" ? "ZIPs" : "towns"}: see the county column.`);
    return out.slice(0, 5);
  }

  // ---------- scores and verdicts: rule-based, from where each figure falls among similar places (percentiles)
  // Every input is the place's own figure when published, else the county's (labelled). The percentile comes from the
  // build: the share of the same kind of place (towns, ZIPs, counties, metros) with a lower value; direction is applied
  // here. Where no percentile exists (the US, or a measure with too few places), the comparison with the US is used.
  const VERDICT = {
    Overview: ["pop_g5|pop_g5_acs", "job_g1|job_g1_annual", "inc_g5_real|pcpi_g5_real", "unemp"],
    Office: ["office_jobs_g5", "qwi_office_net_rate", "cbp_office_estabs_g5", "unemp"],
    "Medical office": ["health_jobs_g5", "age65_g5", "cbp_med_estabs_g5", "pop_g5|pop_g5_acs"],
    Retail: ["pop_g5|pop_g5_acs", "inc_g5_real|pcpi_g5_real", "hh_g5", "retail_jobs_g5"],
    Industrial: ["industrial_jobs_g5", "job_g1|job_g1_annual", "pop_g5|pop_g5_acs", "lfpr"],
    Multifamily: ["zori_g1|al_rent_g1|fmr_g1", "rental_vacancy|al_vacancy", "hh_g5", "permits_per_new_hh"],
  };
  // ZIPs: their own figures first (Census survey, ZIP Business Patterns, Zillow), so ZIPs in one county can differ;
  // county figures fill in only where nothing is published by ZIP, and the verdict says so
  const VERDICT_ZIP = {
    Overview: ["pop_g5_acs", "inc_g5_real", "cbp_estabs_g5", "hh_g5"],
    Office: ["cbp_office_estabs_g5", "cbp_estabs_g5", "ba_share", "office_jobs_g5"],
    "Medical office": ["cbp_med_estabs_g5", "age65_g5", "pop_g5_acs", "health_jobs_g5"],
    Retail: ["pop_g5_acs", "inc_g5_real", "hh_g5", "cbp_retail_estabs_g5"],
    Industrial: ["cbp_ind_estabs_g5", "lfpr", "pop_g5_acs", "industrial_jobs_g5"],
    Multifamily: ["zori_g1", "rental_vacancy", "hh_g5", "rent_g5_real"],
  };
  const LENS_BETTER = { age65_share: 1, permits_per_new_hh: -1, age65_g5: 1 }; // what helps this property type, where the general rule is neutral
  const SCORES = [
    { name: "Demand", inputs: ["pop_g5|pop_g5_acs", "job_g1|job_g1_annual", "inc_g5_real|pcpi_g5_real", "net_mig_per1k", "hh_g5"], dir: {},
      words: ["Strong", "Average", "Weak"], hint: "Strong = people, jobs and income growing", tip: "Population, job, income, migration and household growth" },
    { name: "Supply", inputs: ["permits_per1k", "permits_per_new_hh", "rental_vacancy|al_vacancy"], dir: { permits_per1k: -1, permits_per_new_hh: -1, rental_vacancy: -1, al_vacancy: -1 },
      words: ["Tight", "Balanced", "Loose"], hint: "Tight = little new supply, good for owners", tip: "New housing permitted per resident and per new household, and rental vacancy (less new supply and lower vacancy score higher)" },
    { name: "Pricing", inputs: ["zori_g1|al_rent_g1|fmr_g1", "rent_g5_real", "zhvi_g1|hpi_g1"], dir: { zhvi_g1: 1, hpi_g1: 1 },
      words: ["Strong", "Steady", "Soft"], hint: "Strong = rents and values rising", tip: "Rent growth (last year and 5 years after inflation) and home value growth" },
    { name: "Risk", inputs: ["unemp", "unemp_chg", "top_lq", "fed_jobs_share", "nri_eal_rate", "cmbs_dlq"],
      dir: { unemp: -1, unemp_chg: -1, top_lq: -1, fed_jobs_share: -1, nri_eal_rate: -1, cmbs_dlq: -1 },
      words: ["Lower risk", "Moderate risk", "Higher risk"], hint: "Lower risk = steadier jobs and economy", tip: "Unemployment and its change, reliance on one industry, federal job share, natural hazard losses and CMBS delinquency (lower scores higher)" },
  ];
  const dirFor = (k, extra) => (extra && extra[k] != null ? extra[k] : LENS_BETTER[k] ?? (meta.metrics[k] || {}).better ?? 0);
  // value of k for a place, else from the next column that has it (towns borrow county figures); returns [value, from, period, doc]
  function pickVal(d, k, backups) {
    for (const x of [d, ...(backups || [])]) {
      if (x && x.level !== "us" && x.metrics[k] && x.metrics[k].value != null) return [x.metrics[k].value, x === d ? "" : short(x), x.metrics[k].period, x];
    }
    return [null, "", "", null];
  }
  const backupsOf = (d) => (small(d) ? columns.filter((c) => c !== d && c.level !== "us" && !small(c)) : []);
  // one input: the first measure of "a|b|c" this place (or its county) has, scored 0-100 in the helpful direction
  function scoreInput(d, alt, backups, extra) {
    const opts = alt.split("|");
    for (const x of [d, ...(backups || [])]) {
      if (!x || x.level === "us") continue;
      const k = opts.find((o) => x.metrics[o] && x.metrics[o].value != null && meta.metrics[o]);
      if (!k) continue;
      const v = x.metrics[k], b = dirFor(k, extra);
      if (!b) return null;
      let p = null, how = "";
      if (v.pct != null) { p = b > 0 ? v.pct : 100 - v.pct; how = `${ordinal(Math.round(p))} percentile among ${PEER_WORD[x.peer] || "similar places"}`; }
      else if (us && us.metrics[k] && us.metrics[k].value != null) {
        const j = judge(k, v.value, us.metrics[k].value) || "";
        p = j === "good" ? 67 : j === "bad" ? 33 : 50; how = j === "good" ? "better than the US" : j === "bad" ? "weaker than the US" : "in line with the US";
      }
      if (p == null) return null;
      return { k, v: v.value, p, how, from: x === d ? "" : short(x), peer: x.peer, period: v.period, cached: isCached(v),
        source: v.source || meta.metrics[k].source, page: v.page || meta.metrics[k].page };
    }
    return null;
  }
  function scoreSet(d, inputs, backups, extra) {
    const got = [], miss = [];
    for (const alt of inputs) {
      const r = scoreInput(d, alt, backups, extra);
      if (r) got.push(r); else miss.push(alt.split("|")[0]);
    }
    const need = Math.min(2, inputs.length);
    const score = got.length >= need ? got.reduce((a, r) => a + r.p, 0) / got.length : null;
    return { got, miss, score };
  }
  const band = (s) => (s == null ? "na" : s >= 60 ? "good" : s >= 40 ? "mid" : "weak");
  const labelOf = (k) => meta.metrics[k].label.replace(/ \(.*?\)/g, "");
  // lower-case a label for use mid-sentence, but keep acronyms (CMBS, HUD, ACS) and proper nouns as written
  const lcLabel = (k) => labelOf(k).replace(/^([A-Z])([a-z])/, (_, a, b) => a.toLowerCase() + b);
  function verdict(d, lensName, backups) {
    const set = (d.level === "zcta" && VERDICT_ZIP[lensName]) || VERDICT[lensName] || VERDICT.Overview;
    const r = scoreSet(d, set, backups);
    const borrowed = r.got.filter((x) => x.from);
    const allBorrowed = r.got.length && borrowed.length === r.got.length;
    // percentiles are among the places each figure comes from: county figures are ranked among counties
    const peers = PEER_WORD[allBorrowed ? borrowed[0].peer : d.peer] || "similar places";
    const mixed = borrowed.length && !allBorrowed;
    const word = r.score == null ? "not enough data for a read"
      : mixed ? (r.score >= 60 ? "above average" : r.score >= 40 ? "about average" : "below average")
      : r.score >= 60 ? `stronger than most ${peers}` : r.score >= 40 ? `around the middle of ${peers}` : `weaker than most ${peers}`;
    const srcs = [...new Set(borrowed.map((x) => x.from))].join(" and ");
    const basis = !borrowed.length ? "" : allBorrowed ? `; based on ${srcs} figures, as none of these inputs is published for this ${d.level === "zcta" ? "ZIP" : "town"}`
      : `; ${borrowed.length} of ${r.got.length} inputs use ${srcs} figures`;
    const ins = r.got.map((x) => `${lcLabel(x.k)} ${fmt(x.k, x.v)}${x.from ? " (" + x.from + ")" : ""}, ${x.how}, as of ${asOf(x.period)}${x.cached ? " (cached)" : ""}`);
    const src = [...new Map(r.got.map((x) => [x.source, x.page])).entries()];
    return { text: `${lensName === "Overview" ? "Overall" : lensName}: ${word}${r.score != null ? ` (score ${Math.round(r.score)} of 100${basis})` : ""}.`, inputs: ins,
      miss: r.miss.filter((k) => meta.metrics[k]).map(labelOf), score: r.score, gap: vintageGap(r.got.map((x) => x.period)), src };
  }
  function flags(d, backups, vd) {
    const out = [];
    const gb = geoBasis(d);
    if (gb) out.push(["geo", gb]);
    if (vd && vd.gap) out.push(["vintage", vd.gap]);
    const cached = Object.keys(d.metrics).filter((k) => isCached(d.metrics[k]) && meta.metrics[k]);
    if (cached.length) out.push(["cached", `${cached.length} figure${cached.length > 1 ? "s" : ""} here (${cached.slice(0, 3).map(labelOf).join("; ")}${cached.length > 3 ? "; …" : ""}) come from the previous refresh because the source failed this time. Their "As of" cells say "cached".`]);
    if (lens !== "Overview" && PROXY[lens]) out.push(["proxy", PROXY[lens]]);
    const [fs, ffrom] = pickVal(d, "fed_jobs_share", backups);
    const ufs = us && us.metrics.fed_jobs_share ? us.metrics.fed_jobs_share.value : null;
    if (fs != null && ufs && fs >= 2 * ufs) out.push(["risk", `High federal job share: ${fs.toFixed(1)}% of jobs${ffrom ? " (" + ffrom + ")" : ""}, ${(fs / ufs).toFixed(1)}x the US. Not scored as good or bad, but a risk if federal hiring or leasing is cut.`]);
    const cs = d.metrics.college_share ? d.metrics.college_share.value : null;
    if (cs != null && cs >= 10) out.push(["college", `College town: college and graduate students are ${cs.toFixed(0)}% of residents (Census ACS). Students lower measured household income and raise renter share and household counts, so read those figures with care.`]);
    const allSup = Object.keys(d.suppressed || {}).filter((k) => meta.metrics[k]);
    const crimeSup = allSup.filter((k) => k.startsWith("crime_"));
    if (crimeSup.length) out.push(["supp", `FBI crime figures are marked "Not reliable (incomplete reporting)": too few local police agencies reported a full year to the FBI.`]);
    const sup = allSup.filter((k) => !k.startsWith("crime_"));
    if (sup.length) out.push(["supp", `BLS hides some industry figures here to protect single employers: ${sup.filter((k) => meta.metrics[k]).map(labelOf).join("; ")} ${sup.length > 1 ? "are" : "is"} marked "Not reliable" instead of showing a misleading number.`]);
    return out;
  }
  // 3 to 4 plain sentences for the selected property type, from the figures that matter for it
  function lensLines(d, lensName, backups) {
    const keys = ((meta.lenses || {})[lensName] || {}).key || [];
    const out = [];
    for (const k of keys) {
      if (out.length >= 3) break;
      const [v, from, per, x] = pickVal(d, k, backups);
      if (v == null || !meta.metrics[k]) continue;
      const isSize = ["thousands", "thousand", "count", "thousand sq ft"].includes(unitOf(k));
      const uv = !isSize && us && us.metrics[k] ? us.metrics[k].value : null;
      const m = x.metrics[k], b = dirFor(k);
      let where = "";
      if (m.pct != null) {
        const p = b ? (b > 0 ? m.pct : 100 - m.pct) : m.pct;
        where = b ? (p >= 67 ? `top third of ${PEER_WORD[x.peer] || "peers"}` : p >= 34 ? `middle third of ${PEER_WORD[x.peer] || "peers"}` : `bottom third of ${PEER_WORD[x.peer] || "peers"}`)
          : `higher than ${Math.round(m.pct)}% of ${PEER_WORD[x.peer] || "peers"}`;
      }
      out.push(`${labelOf(k)}: ${fmt(k, v)}${uv != null ? " vs " + fmt(k, uv) + " US" : ""}${where ? ", " + where : ""}${from ? " (" + from + " figure)" : ""}; as of ${asOf(per)}.`);
    }
    const risk = scoreSet(d, SCORES[3].inputs, backups, SCORES[3].dir);
    if (risk.score != null) {
      const worst = risk.got.slice().sort((a, b) => a.p - b.p)[0];
      out.push(`Risk: ${SCORES[3].words[risk.score >= 60 ? 0 : risk.score >= 40 ? 1 : 2].toLowerCase()} (score ${Math.round(risk.score)} of 100); the weakest risk input is ${lcLabel(worst.k)} at ${fmt(worst.k, worst.v)}${worst.from ? " (" + worst.from + ")" : ""}.`);
    }
    return out.slice(0, 4);
  }
  function scoreBoxes(d, backups) {
    return el("div", { class: "scores" }, ...SCORES.map((S) => {
      const r = scoreSet(d, S.inputs, backups, S.dir);
      const bd = band(r.score);
      const word = r.score == null ? "Not enough data" : S.words[bd === "good" ? 0 : bd === "mid" ? 1 : 2];
      const tipText = `${S.name}: ${S.tip}. Each input counts equally${r.got.length ? ` (1/${r.got.length} each)` : ""}.\n` + (r.got.length ? r.got.map((x) => `• ${labelOf(x.k)}: ${fmt(x.k, x.v)}${x.from ? " (" + x.from + ")" : ""}, ${x.how} → ${Math.round(x.p)}`).join("\n") : "") +
        (r.miss.length ? `\nMissing: ${r.miss.filter((k) => meta.metrics[k]).map(labelOf).join("; ")}` : "");
      return el("div", { class: "score " + bd, title: tipText, tabindex: "0" },
        el("span", { class: "s-name", text: S.name }),
        el("span", { class: "s-word", text: word }),
        el("span", { class: "s-num", text: r.score == null ? "—" : `${Math.round(r.score)} / 100` }),
        el("span", { class: "s-hint", text: S.hint }),
        el("span", { class: "s-n", text: `${r.got.length} of ${S.inputs.length} inputs` + (r.miss.filter((k) => meta.metrics[k]).length
          ? `; missing: ${r.miss.filter((k) => meta.metrics[k]).map(labelOf).join("; ")}` : "") }));
    }));
  }
  // the parts of each score, readable without hovering (phones): input, value, its 0-100 part, equal weights
  function scoreDetail(d, backups) {
    const items = SCORES.map((S) => {
      const r = scoreSet(d, S.inputs, backups, S.dir);
      const parts = r.got.map((x) => `${labelOf(x.k)} ${fmt(x.k, x.v)}${x.from ? " (" + x.from + ")" : ""} → ${Math.round(x.p)}`);
      return el("li", { text: `${S.name}: ${r.score == null ? "not scored (needs 2 inputs)" : Math.round(r.score)}${parts.length ? " = average of " + parts.join("; ") : ""}${r.miss.filter((k) => meta.metrics[k]).length ? ". Left out (no data, not counted as 0): " + r.miss.filter((k) => meta.metrics[k]).map(labelOf).join("; ") : ""}.` });
    });
    return el("details", { class: "sdet small" }, el("summary", { text: "How these scores were worked out" }),
      el("ul", {}, ...items), el("p", { class: "muted", text: "Each input is where the place ranks among the same kind of place (0 = weakest, 100 = strongest), all weighted equally." }));
  }
  function renderTakeaways() {
    const places = columns.filter((c) => c.level !== "us");
    const box = $("#takeaways");
    if (!places.length) { box.hidden = true; return; }
    box.hidden = false;
    $("#tk-title").textContent = places.length > 1 ? "Summary" : "Summary for " + short(places[0]);
    box.classList.toggle("multi", places.length > 1);
    $("#tk-list").replaceChildren(...places.map((d) => {
      const backups = backupsOf(d);
      const vd = verdict(d, lens, backups);
      const lines = lens === "Overview" ? takeaways(d).slice(0, 4) : lensLines(d, lens, backups);
      const fl = flags(d, backups, vd);
      return el("div", { class: "tk-one" },
        places.length > 1 ? el("h3", { text: short(d) }) : null,
        scoreBoxes(d, backups),
        scoreDetail(d, backups),
        el("p", { class: "verdict" }, el("strong", { text: vd.text }), " ",
          el("span", { class: "muted small", text: (vd.inputs.length ? "Inputs: " + vd.inputs.join("; ") + "." : "") + (vd.miss.length ? " Missing: " + vd.miss.join("; ") + "." : "") }),
          vd.src.length ? el("span", { class: "muted small vsrc" }, " Sources: ", ...vd.src.flatMap(([n, u], i) => [i ? "; " : "",
            u ? el("a", { href: u, target: "_blank", rel: "noopener noreferrer", text: n }) : n]), ".") : null),
        fl.length ? el("ul", { class: "flags" }, ...fl.map(([c, t]) => el("li", { class: "flag " + c, text: t }))) : null,
        el("ul", {}, ...lines.map((t) => el("li", { text: t }))));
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
      let hits = await runSearch(text);
      if (hits.length === 1 && hits[0].type === "nozip") {
        list.replaceChildren(el("li", { class: "none", text: `ZIP ${hits[0].name} isn't in this build: the Census publishes ZIP figures only for residential ZIPs, and pages are built for ZIPs with 1,000+ residents. Try the town or county name.` }));
        active = -1; list.hidden = false; return;
      }
      // an area that isn't a Census town (Hunt Valley, MD): say which ZIP, town and county it's in, ahead of any
      // look-alike names elsewhere (Hunting Valley, OH)
      const al = await DataAPI.alias(text).catch(() => []);
      const aliasItems = al.map((a) => {
        const zl = a.zips.join(" and ");
        const where = a.curated ? `ZIP ${zl} cover${a.zips.length > 1 ? "" : "s"} it${a.townName ? `, and the closest Census town is ${placeName(a.townName)}` : ""}`
          : `The nearest ZIP is ${a.zip}${a.townName ? `, and the nearest town is ${placeName(a.townName)} (${a.miles} mi away)` : ""}`;
        const li = el("li", { class: "alias" }, el("span", { class: "tag", text: "Not a town" }),
          el("span", { class: "nm", text: `${a.name} isn't a Census town.${a.countyName ? ` It's in ${a.countyName}.` : ""} ${where}.` }));
        for (const z of a.zips.slice(0, 2)) {
          const bz = el("button", { type: "button", class: "add", text: `Open ZIP ${z}` });
          bz.addEventListener("mousedown", (ev) => { ev.preventDefault(); ev.stopPropagation(); DataAPI.search(z).then((h) => h[0] && h[0].go && pick(h[0], false)); });
          li.append(bz);
        }
        if (a.town) {
          const bt = el("button", { type: "button", class: "add", text: `Open ${placeName(a.townName)}` });
          bt.addEventListener("mousedown", (ev) => { ev.preventDefault(); ev.stopPropagation(); pick({ type: "place", name: a.townName, go: [a.town, a.county] }, false); });
          li.append(bt);
        }
        if (a.countyName) {
          const bc = el("button", { type: "button", class: "add", text: `Open ${a.countyName.replace(/, [A-Z]{2}$/, "")}` });
          bc.addEventListener("mousedown", (ev) => { ev.preventDefault(); ev.stopPropagation(); DataAPI.search(a.countyName).then((h) => { const c = h.find((x) => x.id === a.county); if (c) pick(c, false); }); });
          li.append(bc);
        }
        return li;
      });
      if (aliasItems.length) { // keep only look-alikes in the same state as the area named
        const sts = new Set(al.map((a) => a.name.slice(-2)));
        hits = hits.filter((h) => sts.has((h.name.match(/, ([A-Z]{2})\b/) || [])[1]));
      }
      list.replaceChildren(...hits.map((h, i) => {
        const tag = { place: "Town", county: "County", micro: "Micro area", metro: "Metro", zip: "ZIP" }[h.type] || "Area";
        const li = el("li", { role: "option", "data-i": i },
          el("span", { class: "tag", text: tag }), el("span", { class: "nm", text: h.type === "place" ? placeName(h.name) : h.type === "zip" ? h.name.replace(/^ZIP /, "") : h.name }));
        if (columns.length) {
          const add = el("button", { type: "button", class: "add", text: "+ Compare" });
          add.addEventListener("mousedown", (ev) => { ev.preventDefault(); ev.stopPropagation(); pick(h, true); });
          li.append(add);
        }
        li.addEventListener("mousedown", (ev) => { ev.preventDefault(); pick(h, false); });
        return li;
      }));
      if (aliasItems.length) list.prepend(...aliasItems);
      else if (!hits.length) list.replaceChildren(el("li", { class: "none", text: "No match. Try \"Town, ST\", a 5-digit ZIP, a county or a metro name." }));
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
        : hit.type === "zip" ? `${hit.name} is shown next to its main county and metro, because jobs, wages and permits are only published down to the county` : "";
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
    if (!pb.hidden) { pb.textContent = `Compare to 3 similar ${PEER_WORD[pd.peer] || "places"}`; pb.title = "Same kind of place, within 2x the population and with a similar office-job share; same state first, then the same Census region. The reasons appear under the place names once added."; }
    $("#context").textContent = context;
    const chips = columns.map((c, i) => {
      const x = el("button", { type: "button", class: "x", "aria-label": "Remove " + c.name, text: "×" });
      x.addEventListener("click", () => { columns.splice(i, 1); if (!columns.length) context = ""; update(); });
      return el("span", { class: "chip" + (i === 0 ? " first" : "") }, el("span", { class: "tag", text: levelTag(c) }), el("span", { text: c.name.replace(/ (metro|micro) area$/i, "").replace(/^ZIP /, ""), title: c.name }), x);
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
    const shownPeers = (first.peers || []).filter((id) => columns.some((c) => c.id === id));
    if (shownPeers.length && first.peer_why) {
      const names = Object.fromEntries(columns.map((c) => [c.id, short(c)]));
      rel.append(el("details", { class: "why" }, el("summary", { text: `Why these ${shownPeers.length} peers?` }),
        el("ul", {}, ...shownPeers.map((id) => el("li", {}, el("strong", { text: names[id] + ": " }), first.peer_why[id] || "")))));
    }
    if (first.also && first.also.length) rel.append(el("p", { class: "muted small also", text: `${short(first)} also extends into ${first.also.join(", ")}. Figures use its main county only.` }));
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
    { k: "pop_k", sub: "pop_g5", subl: "over 5 years", sub2: "pop_g5_acs", subl2: "between surveys ~5 years apart (ACS)", series: "Population", label: "Population" },
    { k: "jobs_k", sub: "job_g1", subl: "last 12 months (monthly survey)", sub2: "job_g1_annual", subl2: "latest full year (QCEW)", series: ["Nonfarm jobs", "Jobs (QCEW)"], label: "Nonfarm jobs" },
    { k: "office_jobs_g5", sub: "office_jobs_g1", subl: "last year", series: "Office-using jobs", label: "Office-using job growth since 2019", noUSsub: true, alt: { k: "office_jobs_k", label: "Office-using jobs", series: "Office-using jobs" } },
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
    office_jobs_g5: "Office-using jobs", office_jobs_g1: "Office-using jobs", office_jobs_g10: "Office-using jobs", office_jobs_share: "Office-using jobs", office_jobs_k: "Office-using jobs", pop_g5_acs: "Population",
    health_jobs_g5: "Healthcare jobs", health_jobs_g1: "Healthcare jobs", health_jobs_g10: "Healthcare jobs", retail_jobs_g5: "Retail jobs",
    industrial_jobs_g5: "Industrial jobs", leisure_jobs_g5: "Leisure and hospitality jobs", estabs_g5: "Private establishments",
    permits_units: "Housing units permitted", permits_g5: "Housing units permitted", permits_g1: "Housing units permitted",
    al_rent_g1: "zori", unemp: "Unemployment rate", unemp_chg: "Unemployment rate", zori: "zori", zori_g1: "zori", zhvi: "zhvi", zhvi_g1: "zhvi",
    fmr_2br: "HUD Fair Market Rent", fmr_g1: "HUD Fair Market Rent", pcpi: "Per-capita personal income", pcpi_g5_real: "Per-capita personal income",
    hpi_g1: "House price index", hpi_cagr5: "House price index", list_price: "Median listing price", gdp_cagr5: "Real GDP", rf_price: "median sale price" };
  // trend caption: the years the line covers; when the line stops before the figure's own period, say so
  const sparkCap = (pts, v) => {
    const a = String(pts[0][0]).slice(0, 4), b = String(pts[pts.length - 1][0]).slice(0, String(pts[pts.length - 1][0]).length > 4 ? 7 : 4);
    const ys = v && String(v.period || "").match(/(19|20)\d\d/g);
    const fe = ys ? Math.max(...ys.map(Number)) : null;
    const note = fe && +b.slice(0, 4) < fe ? ` (latest point ${b.slice(0, 4)}; figure is ${fe})` : "";
    return el("span", { class: "rk", text: `Trend ${a} to ${b}${note}` });
  };
  // trend line cut to start where the figure's period starts (a 2019-2025 change shows 2019 onward)
  const fromYear = (v) => { const m = v && String(v.period || "").match(/^(?:[A-Za-z]{3} )?((?:19|20)\d\d)[-– ]/); return m ? +m[1] : null; };
  const cropTo = (pts, y0) => { if (!pts || !y0) return pts; const c = pts.filter((p) => +String(p[0]).slice(0, 4) >= y0); return c.length > 2 ? c : pts; };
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
      card.append(el("span", { class: "rk", text: "As of " + asOf(v.period) + (lagged(v.period) ? " (lagged: newest published)" : "") }));
      const pts = cropTo(seriesFor(d, SERIES_OF[k]), /_g5|_g10|cagr/.test(k) ? fromYear(v) : null);
      if (pts) card.append(spark(pts), sparkCap(pts, v));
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
      card.append(el("span", { class: "rk", text: "As of " + asOf(v.period) }));
      const pts = seriesFor(d, spec.series);
      if (pts) card.append(spark(pts), sparkCap(pts, v));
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
  const collapsed = new Set(), expanded = new Set(); // the reader's own open/close choices win over the defaults
  // the jump menu: one link per part of the page, opening every section that belongs to it
  const JUMPS = [["Demand", /^Demand/], ["Supply", /^Supply/], ["Pricing", /^Pricing|^Cost of living/], ["Risk", /^Risk|vacancy proxy/i],
    ["Property records", /property records/i], ["CMBS", /CMBS/], ["GSA", /Federal government leases/]];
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
      const present = keys.filter((k) => meta.metrics[k] && (cols.some((c) => c.metrics[k] && c.metrics[k].value != null)
        || columns.some((c) => ["fail", "supp"].includes(missing(k, c).cls))) && passFilter(k, cols));
      const filtering = dataFilter.text || dataFilter.mode !== "all";
      if (!present.length) return;
      const id = "s" + si;
      nav.push([section, id]);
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
          const td = el("td", { class: "num" + (c === us ? " us" : "") + (has ? "" : " blank " + miss.cls) + (j ? " " + j : ""), "data-label": short(c) },
            has ? el("span", { class: "v" + dir, text: fmt(k, v.value) }) : miss.text);
          td.title = has ? `${v.period} · ${v.source}` + (j ? (j === "good" ? " · better than the US" : " · weaker than the US") : "") + (isCached(v) ? " · " + cachedTitle(v) : "") : miss.title;
          if (has && v.rank && c !== us) td.append(el("span", { class: "rk", text: `${ordinal(v.rank)} of ${v.of.toLocaleString("en-US")}` }));
          if (isCached(v)) { td.classList.add("cached"); td.append(el("span", { class: "rk", text: "cached" })); }
          tr.append(td);
        }
        if (single) {
          const a = columns[0].metrics[k], u = us && us.metrics[k];
          const d = a && u ? vsUS(k, a.value, u.value) : null;
          const j = a && u ? judge(k, a.value, u.value) : "";
          tr.append(el("td", { class: "num vs " + (d ? (d.d > 0 ? "up" : d.d < 0 ? "down" : "") : "muted") + (j ? " " + j : ""), "data-label": "vs US", text: d ? d.text : "" }));
        }
        const first = cols.map((c) => c.metrics[k]).find((v) => v && v.value != null);
        const lag = first && lagged(first.period);
        tr.append(el("td", { class: "asof" + (lag ? " lag" : ""), "data-label": "As of", title: first ? first.period + (lag ? " · lagged: this is the newest period the source has published" : "") : "",
          text: first ? asOf(first.period) + (lag ? " · lagged" : "") : "" }));
        const src = el("td", { class: "src", "data-label": "Source" },
          el("a", { href: (first && first.page) || m.page, target: "_blank", rel: "noopener noreferrer", text: m.source }));
        tr.append(src);
        return tr;
      };
      const rows = groupRows(section, present).flatMap(([name, ks]) => [
        ...(name ? [el("tr", { class: "subhead" }, el("th", { colspan: String(ncol), scope: "colgroup", text: name }))] : []),
        ...ks.map(rowFor)]);
      const det = el("details", { class: "sec", id }, el("summary", {}, el("h3", {}, section, el("span", { class: "count", text: ` ${present.length} measure${present.length === 1 ? "" : "s"}` }))));
      // open by default: the first three sections for the chosen property type; the rest start closed (shorter page)
      const byDefault = secs.length < 3 && !(window.matchMedia && window.matchMedia("(max-width: 640px)").matches && secs.length >= 1);
      if (filtering || expanded.has(section) || (!collapsed.has(section) && byDefault)) det.open = true;
      det.addEventListener("toggle", () => { if (det.open) { collapsed.delete(section); expanded.add(section); } else { expanded.delete(section); collapsed.add(section); } });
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
        el("th", { scope: "row" }, el("span", { text: (p.addr || "No street address on the tax roll").replace(/^SDAT account (\d+)/, "No street address on the tax roll (account $1)") }),
          el("span", { class: "rk", text: [p.city + ", " + p.st, p.type, p.yr ? "built " + p.yr : ""].filter(Boolean).join(" · ") }),
          p.why || (!p.psf && !p.why) ? el("span", { class: "rk why", text: p.why || "Price per sq ft not available: building size isn't on the roll for this sale" }) : null),
        el("td", { "data-label": "Sale date", text: p.date }),
        el("td", { class: "num", "data-label": "Price", text: fmt("prop_sales_vol", p.price) }),
        el("td", { class: "num", "data-label": "Sq ft", title: p.sf ? "" : (p.why || ""), text: p.sf ? Math.round(p.sf).toLocaleString("en-US") : "n/a" }),
        el("td", { class: "num", "data-label": "$/sq ft", title: p.psf ? "" : (p.why || ""), text: p.psf ? "$" + p.psf.toLocaleString("en-US") : "n/a" })));
      const thru = Object.entries(sl.sales_through || {}).map(([st, dt]) => `${st} ${new Date(dt + "T00:00:00").toLocaleString("en-US", { month: "short", year: "numeric" })}`).join(", ");
      prSec.append(el("h4", { class: "subhead", text: `Largest sales in the last 24 months: ${short(sl)}${thru ? " (recorded through " + thru + ")" : ""}` }),
        el("div", { class: "tablewrap" }, el("table", { class: "loans" },
          el("colgroup", {}, el("col", { class: "c-prop" }), el("col", {}), el("col", {}), el("col", {}), el("col", {})),
          el("thead", {}, el("tr", {}, el("th", { text: "Property" }), el("th", { text: "Sale date" }), el("th", { class: "num", text: "Price" }),
            el("th", { class: "num", text: "Building sq ft" }), el("th", { class: "num", text: "Price / sq ft" }))),
          el("tbody", {}, ...rows))),
        el("p", { class: "muted small pad", text: "Recorded market sales from the state tax roll (Maryland SDAT, New Jersey MOD-IV, DC Office of Tax and Revenue). The roll lags: it holds sales recorded up to the date shown, so the newest months are missing. A sale of several parcels at one price is shown once, under the first parcel with a street address. Building size is only on Maryland's roll, and price per sq ft is left out (n/a, with the reason) when the size is missing, covers only part of the sale, or is under 2,000 sq ft. Owner names and deeds: SDAT Real Property Search (MD), the county tax board (NJ) or MyTax.DC.gov." }));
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
    const jumps = JUMPS.map(([name, re]) => [name, nav.filter(([sec]) => re.test(sec)).map(([, id]) => id)]).filter(([, ids]) => ids.length);
    $("#secnav").replaceChildren(el("span", { class: "jl", text: "Jump to" }), ...jumps.map(([name, ids]) => {
      const a = el("a", { href: "#" + ids[0], text: name });
      a.addEventListener("click", (ev) => {
        ev.preventDefault();
        ids.forEach((id) => { const d = document.getElementById(id); if (d) d.open = true; });
        const t = document.getElementById(ids[0]);
        if (t) t.scrollIntoView({ behavior: "smooth", block: "start" });
      });
      return a;
    }), el("a", { href: "#takeaways", text: "Summary", class: "top" }));
    const n = secs.reduce((a, x) => a + x.querySelectorAll("tbody tr:not(.subhead)").length, 0);
    $("#df-count").textContent = dataFilter.text || dataFilter.mode !== "all" ? `${secs.length ? n + " rows match" : "Nothing matches"}` : "";
    $("#sections").replaceChildren(...(secs.length ? secs : [el("p", { class: "muted small pad", text: "No measures match this filter. Clear it to see everything." })]));
  }

  const KASTLE = ["Austin", "Chicago", "Dallas", "Houston", "Los Angeles", "New York", "Philadelphia", "San Francisco", "San Jose", "Washington"];
  const RECORDS = {
    MD: "Maryland: SDAT Real Property Search (owner, assessed value, sale history); the sales and price per sq ft above come from the same roll. Deeds: the county Circuit Court land records (mdlandrec.net)",
    NJ: "New Jersey: the county tax board's MOD-IV records and the county clerk for deeds; the sales above come from the state's MOD-IV roll",
    DC: "DC: MyTax.DC.gov real property search and the Recorder of Deeds; the sales above come from the DC tax roll",
  };
  function renderBlind() {
    const cty = columns.find((c) => c.level === "county"), met = columns.find((c) => c.level === "cbsa");
    const st = ((columns.find((c) => c.level !== "us") || {}).states || [])[0];
    const county = cty ? cty.name : columns.length ? "the county" : "the county";
    const metro = met ? met.name.replace(/ (metro|micro) area$/i, "") + " area" : cty ? "the area" : "the market";
    const records = RECORDS[st] || `${cty ? cty.name + "'s" : "The county"} assessor or property appraiser website (owner, assessed value, sales) and the county recorder of deeds for sale history`;
    const mName = met ? met.name.split(/[-,]/)[0] : "";
    const kastle = mName && KASTLE.some((k) => mName.startsWith(k))
      ? `The Kastle Back to Work Barometer (free, weekly) covers ${mName}; the Placer.ai Office Index (free monthly article) covers large metros`
      : `The Placer.ai Office Index (free monthly article, large metros only)${mName ? `. The Kastle Back to Work Barometer covers 10 large metros and not ${mName}` : " and the Kastle Back to Work Barometer (10 large metros)"}`;
    const fill = (t) => t.replace(/\{county\}/g, county).replace(/\{metro\}/g, metro).replace(/\{records\}/g, records).replace(/\{kastle\}/g, kastle).replace(/\{place\}/g, columns[0] ? short(columns[0]) : "the place");
    $("#blindlist").replaceChildren(...meta.blind_spots.map((b) => typeof b === "string" ? el("li", { text: fill(b) })
      : el("li", {}, el("strong", { text: fill(b.item) }), el("span", { class: "where", text: "Where to get it: " + fill(b.where) }))));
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
    renderBlind();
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
  // ---------- one-pager: the first place on one printed page (scores, verdict, key figures with sources, caveats)
  const ONE_KEYS = {
    Overview: ["pop_k", "pop_g5|pop_g5_acs", "jobs_k", "job_g1|job_g1_annual", "office_jobs_g5", "unemp", "med_hhi", "inc_g5_real|pcpi_g5_real", "zori|fmr_2br", "zori_g1|fmr_g1", "permits_per_new_hh"],
  };
  function buildOnePager() {
    const d = columns.find((c) => c.level !== "us");
    if (!d) return null;
    const backups = backupsOf(d);
    const vd = verdict(d, lens, backups);
    const keys = lens !== "Overview" && meta.lenses[lens] ? meta.lenses[lens].key : ONE_KEYS.Overview;
    const rows = [];
    for (const alt of keys) {
      if (rows.length >= 9) break;
      const k = alt.split("|").find((o) => meta.metrics[o] && pickVal(d, o, backups)[0] != null);
      if (!k || rows.some((r) => r.k === k)) continue;
      const [v, from, per, x] = pickVal(d, k, backups);
      const isSize = ["thousands", "thousand", "count", "thousand sq ft"].includes(unitOf(k));
      const uv = !isSize && us && us.metrics[k] ? us.metrics[k].value : null;
      rows.push({ k, v, from, per, src: x.metrics[k].source || meta.metrics[k].source, uv, cached: isCached(x.metrics[k]) });
    }
    const fl = flags(d, backups, vd);
    const lagRows = rows.filter((r) => lagged(r.per)).map((r) => labelOf(r.k));
    const caveats = [
      "Rule-based, not a recommendation: scores rank each figure against the same kind of place (percentiles), and the verdict averages its inputs. Nothing is added that isn't in the public data.",
      ...fl.map(([, t]) => t),
      ...(backups.length && rows.some((r) => r.from) ? [`Figures marked with a county name are the county's: they aren't published for ${small(d) ? (d.level === "zcta" ? "ZIPs" : "towns") : "this place"}.`] : []),
      ...(lagRows.length ? [`Lagged sources (newest release is two or more years old): ${lagRows.join("; ")}.`] : []),
      "Not covered by free data: vacancy, absorption and asking rents by property type, cap rates and lease comps. See broker quarterly reports or CoStar.",
    ];
    const one = $("#one");
    one.replaceChildren(
      el("h1", { text: `${d.name}: ${lens === "Overview" ? "market" : lens.toLowerCase()} one-pager` }),
      el("p", { class: "muted small", text: `Market lookup · data refreshed ${meta.built} UTC · ${location.href}` }),
      scoreBoxes(d, backups),
      el("p", { class: "verdict" }, el("strong", { text: vd.text }), " ", el("span", { class: "small", text: vd.inputs.length ? "Inputs: " + vd.inputs.join("; ") + "." : "" }),
        vd.miss.length ? el("span", { class: "small muted", text: " Missing: " + vd.miss.join("; ") + "." }) : ""),
      el("table", { class: "one-t" },
        el("thead", {}, el("tr", {}, el("th", { text: "Key figure" }), el("th", { class: "num", text: short(d) }), el("th", { class: "num", text: "US" }), el("th", { text: "As of" }), el("th", { text: "Source" }))),
        el("tbody", {}, ...rows.map((r) => el("tr", {}, el("th", { scope: "row", text: labelOf(r.k) + (r.from ? ` (${r.from})` : "") }),
          el("td", { class: "num", text: fmt(r.k, r.v) }), el("td", { class: "num", text: r.uv != null ? fmt(r.k, r.uv) : "—" }),
          el("td", { text: asOf(r.per) + (lagged(r.per) ? " (lagged)" : "") + (r.cached ? " (cached)" : "") }), el("td", { text: r.src }))))),
      el("h2", { text: "Caveats" }),
      el("ul", {}, ...caveats.map((t) => el("li", { text: t }))));
    return one;
  }
  $("#onepager").addEventListener("click", () => {
    if (!buildOnePager()) return;
    document.body.classList.add("print-one");
    $("#one").hidden = false;
    const done = () => { document.body.classList.remove("print-one"); $("#one").hidden = true; window.removeEventListener("afterprint", done); };
    window.addEventListener("afterprint", done);
    window.print();
  });
  window.addEventListener("beforeprint", () => { if (!document.body.classList.contains("print-one")) document.querySelectorAll("#sections details").forEach((d) => (d.open = true)); });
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
      [`Data refreshed ${meta.built} UTC. Exported ${new Date().toISOString().slice(0, 10)}.`], [location.href],
      ...cols.filter((c) => c.geo_basis).map((c) => ["Geography: " + geoBasis(c)]),
      ["A blank number has its reason in the 'as of' cell: Not reliable (suppressed or incomplete reporting), Source failed, Source down, or Not published."], []];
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
          ...cols.flatMap((c) => { const v = c.metrics[k]; return v && v.value != null ? [num(k, v.value), (v.period || "") + (isCached(v) ? ` (cached from ${String(v.cached_since || "").slice(0, 10)}: source failed)` : "")] : ["", statusText(k, c)]; }),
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
    if (sourceList && sourceList.sources) {
      rows.push([], ["Sources and terms (from the site's source manifest; status is for this refresh)"], ["Source", "Publisher", "Terms", "Status", "Latest period", "Link"],
        ...sourceList.sources.filter((x) => !["not used"].includes(x.status)).map((x) => [x.name, x.publisher, x.licence, x.status, x.as_of || "", x.url]));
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
    const none = [...columns, us].filter((c) => c && !series.some((x) => x.doc === c)).map((c) => `${c === us ? "US" : short(c)} (${Object.keys(c.failed || {}).length ? "source failed in the last refresh" : "not published for this place"})`);
    const caption = el("p", { class: "muted small", text: `${g.label}${chartState.index ? `, indexed to 100 in ${Math.floor(baseX)}` : ""}. ${span}. Source: ${g.src}. US shown dashed. Annual series are plotted at mid-year.${none.length ? " No line for " + none.join("; ") + "." : ""}` });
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
  // size of the market for each property type: minimum-base filter, shrinkage weight and the size column
  const SIZE = {
    // small: under this (thousands), a row is flagged "small market, lower confidence": a few openings or closings
    // move its growth rates a lot
    Office: { k: "office_jobs_k", word: "office-using jobs", opts: [0, 1, 2, 5, 10, 25], def: 2, small: 5 },
    "Medical office": { k: "pop_k", word: "residents", opts: [0, 10, 25, 50, 100], def: 25, small: 50 },
    Retail: { k: "pop_k", word: "residents", opts: [0, 10, 25, 50, 100], def: 25, small: 50 },
    Industrial: { k: "jobs_k", word: "jobs", opts: [0, 5, 10, 25, 50], def: 10, small: 25 },
    Multifamily: { k: "households_k", word: "households", opts: [0, 5, 10, 25, 50], def: 10, small: 20 },
  };
  // towns have no job counts, so every town is sized by population; counties and metros by the type's own measure
  const sizeOf = (r, sz) => (r.l === "place" ? r.m.pop_k ?? null : r.m[sz.k] != null ? r.m[sz.k] : null);
  function screenScore(rows, type) {
    const dirOf = (k) => LENS_BETTER[k] ?? (meta.metrics[k] || {}).better ?? 0;
    const sz = SIZE[type] || SIZE.Retail;
    let keys = (meta.lenses[type] || {}).key || [];
    const cover = (k) => rows.filter((r) => r.m[k] != null).length;
    if (keys.includes("job_g1") && keys.includes("job_g1_annual")) keys = keys.filter((k) => k !== (cover("job_g1") >= cover("job_g1_annual") ? "job_g1_annual" : "job_g1"));
    keys = keys.filter((k) => dirOf(k) && meta.metrics[k] && cover(k) >= Math.max(3, rows.length * 0.5)).slice(0, 6);
    // small bases swing: growth rates are pulled toward the list average in proportion to size (weight = size / (size + median size))
    const sizes = rows.map((r) => sizeOf(r, sz)).filter((v) => v != null).sort((a, b) => a - b);
    const med = sizes.length ? sizes[Math.floor(sizes.length / 2)] : 0;
    const shrunk = {};
    for (const k of keys) {
      if (!isChange(k) || !med) continue;
      const vs = rows.map((r) => r.m[k]).filter((v) => v != null);
      const mean = vs.reduce((a, b) => a + b, 0) / (vs.length || 1);
      shrunk[k] = (r) => { const sv = sizeOf(r, sz); const w = sv != null ? sv / (sv + med) : 0; return mean + (r.m[k] - mean) * w; };
    }
    const val = (r, k) => (r.m[k] == null ? null : shrunk[k] ? shrunk[k](r) : r.m[k]);
    const pct = {};
    for (const k of keys) {
      const vals = rows.map((r) => val(r, k)).filter((v) => v != null).sort((a, b) => a - b);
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
      const ps = keys.filter((k) => r.m[k] != null).map((k) => pct[k](val(r, k)));
      const size = sizeOf(r, sz);
      // a county or metro whose size BLS hides isn't scored: its growth rates can't be weighed
      const ok = ps.length >= need && (size != null || r.l === "place" || sz.k === "pop_k");
      return { r, n: ps.length, size, score: ok ? (ps.reduce((a, b) => a + b, 0) / ps.length) * 100 : null };
    });
    scored.sort((a, b) => (b.score ?? -1) - (a.score ?? -1) || (b.r.m.pop_k || 0) - (a.r.m.pop_k || 0));
    return { keys, scored, need, dirOf, sz, shrunk: Object.keys(shrunk), med };
  }
  // data completeness for one screener row: measures used, suppressed or cached inputs, thin CMBS sample
  function coverage(x, keys) {
    const bits = [];
    if (x.n < keys.length) bits.push(`${x.n} of ${keys.length} measures`);
    const sup = (x.r.x || []).filter((k) => keys.includes(k) || /^crime_|_jobs/.test(k));
    if (sup.length) bits.push(`${sup.length} suppressed`);
    const cached = (x.r.c || []).filter((k) => keys.includes(k));
    if (cached.length) bits.push(`${cached.length} cached`);
    if (keys.some((k) => k.startsWith("cmbs_")) && x.r.m.cmbs_n != null && x.r.m.cmbs_n < 5) bits.push(`thin CMBS sample (${x.r.m.cmbs_n} properties)`);
    return bits.length ? "Coverage: " + bits.join(", ") : "";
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
    const setBase = () => {
      const sz = SIZE[$("#sc-type").value] || SIZE.Retail;
      $("#sc-base-l").firstChild.textContent = `Min. ${sz.word} `;
      $("#sc-base").replaceChildren(...sz.opts.map((v) => el("option", { value: String(v), text: v ? `${v},000+` : "Any" })));
      $("#sc-base").value = String(sz.def);
    };
    setBase();
    $("#sc-type").addEventListener("change", setBase);
    $("#sc-go").addEventListener("click", runScreen);
  }
  async function runScreen() {
    const st = $("#sc-state").value, type = $("#sc-type").value, level = $("#sc-level").value, min = +$("#sc-min").value;
    const inc = ($("#sc-inc") && $("#sc-inc").value) || "";
    const [incLo, incHi] = inc ? inc.split("-").map((x) => +x * 1000) : [null, null];
    const out = $("#sc-out");
    if (!st) { out.replaceChildren(el("p", { class: "muted small", text: "Choose a state first." })); return; }
    try { localStorage.setItem("screen", JSON.stringify({ "sc-state": st, "sc-type": type, "sc-level": level, "sc-min": String(min), "sc-inc": inc })); } catch (_) {}
    out.replaceChildren(el("p", { class: "muted small", text: "Loading…" }));
    let data;
    try { data = await DataAPI.screen(st); } catch (_) { out.replaceChildren(el("p", { class: "muted small", text: "No screening data for this state in this build." })); return; }
    const szs = SIZE[type] || SIZE.Retail, base = +$("#sc-base").value || 0;
    // the minimum base applies to places that publish the size measure (towns have no job counts, so they use population only)
    const rows = data.rows.filter((r) => r.l === level && (r.m.pop_k || 0) >= min && (sizeOf(r, szs) == null ? level === "place" || !base : sizeOf(r, szs) >= base)
      && (incLo == null || (r.m.med_hhi != null && r.m.med_hhi >= incLo && r.m.med_hhi < incHi)));
    const word = SC_LEVEL_WORD[level];
    if (rows.length < 3) { out.replaceChildren(el("p", { class: "muted small", text: `Only ${rows.length} ${word} in ${STATE_NAME[st]} match. Lower the minimum population or pick another level.` })); return; }
    const { keys, scored, need, dirOf, sz, shrunk, med } = screenScore(rows, type);
    let sortBy = null, sortDir = -1;
    if (!keys.length) { out.replaceChildren(el("p", { class: "muted small", text: `Not enough ${type.toLowerCase()} figures for ${word} here. Try counties or metros.` })); return; }
    const show = keys.slice(0, 4);
    let limit = 25;
    const draw = () => {
      const order = sortBy == null ? scored : scored.slice().sort((a, b) => {
        const va = sortBy === "size" ? a.size : sortBy === "fit" ? a.score : a.r.m[sortBy], vb = sortBy === "size" ? b.size : sortBy === "fit" ? b.score : b.r.m[sortBy];
        return (va == null) - (vb == null) || sortDir * ((va ?? 0) - (vb ?? 0));
      });
      const rank = new Map(scored.map((x, i) => [x, x.score == null ? null : i + 1]));
      const body = order.slice(0, limit).map((x) => {
        const open = el("button", { type: "button", class: "open", text: "Open" });
        open.addEventListener("click", () => openIds(x.r.go));
        return el("tr", {},
          el("td", { class: "num", "data-label": "Rank", text: rank.get(x) == null ? "—" : String(rank.get(x)) }),
          el("th", { scope: "row" }, x.r.n.replace(/ (metro|micro) area$/i, "").replace(/, [A-Z]{2}$/, ""),
            x.size != null && x.size < sz.small ? el("span", { class: "smallmkt", title: `Under ${sz.small},000 ${sz.word}: a few openings or closings move the growth rates a lot`, text: "small market, lower confidence" }) : "",
            coverage(x, keys) ? el("span", { class: "cov", text: coverage(x, keys) }) : ""),
          el("td", { class: "num", "data-label": "Population", text: x.r.m.pop_k != null ? fmt("pop_k", x.r.m.pop_k) : "—" }),
          sz.k !== "pop_k" ? el("td", { class: "num", "data-label": sz.word, text: x.size != null ? (x.size >= 1000 ? (x.size / 1000).toFixed(2) + "M" : x.size.toFixed(1) + "K") : "—" }) : null,
          el("td", { class: "num fit", "data-label": "Fit", title: `Based on ${x.n} of ${keys.length} measures` },
            x.score == null ? (x.size == null && x.r.l !== "place" && sz.k !== "pop_k" ? "size hidden by BLS" : "too little data") : String(Math.round(x.score)), x.score == null ? "" : el("span", { class: "bar", style: `width:${Math.round(x.score / 2)}px` })),
          ...show.map((k) => {
            const b = (x.r.b || []).includes(k);
            return el("td", { class: "num" + (b ? " borrow" : ""), "data-label": meta.metrics[k].label, title: b ? "County figure (not published for towns)" : "", text: fmt(k, x.r.m[k]) });
          }),
          el("td", {}, open));
      });
      function sortTh(key, label) {
        const on = sortBy === key || (sortBy == null && key === "fit");
        const th = el("th", { class: "num sortable" + (on ? " on" : ""), title: `Sort by ${label}`, "aria-sort": on ? (sortDir > 0 ? "ascending" : "descending") : "none" },
          el("button", { type: "button", text: label + (on ? (sortDir > 0 ? " ▲" : " ▼") : "") }));
        th.firstChild.addEventListener("click", () => { if (sortBy === key) sortDir = -sortDir; else { sortBy = key; sortDir = -1; } draw(); });
        return th;
      }
      const more = scored.length > limit ? el("button", { type: "button", text: `Show all ${scored.length}` }) : "";
      if (more) more.addEventListener("click", () => { limit = scored.length; draw(); });
      const dl = el("button", { type: "button", text: "Download this list (CSV)" });
      dl.addEventListener("click", () => {
        const lines = [[`${type} fit: ${word} in ${STATE_NAME[st]}, data refreshed ${meta.built} UTC`], [],
          ["Rank", "Place", "Population (thousands)", `Size: ${sz.word} (thousands)`, "Fit score (0-100)", "Measures used", "Coverage notes", ...keys.map((k) => meta.metrics[k].label)],
          ...scored.map((x, i) => [x.score == null ? "" : i + 1, x.r.n, x.r.m.pop_k ?? "", x.size ?? "", x.score == null ? "" : Math.round(x.score), x.n,
            [coverage(x, keys).replace(/^Coverage: /, ""), x.size != null && x.size < sz.small ? "small market, lower confidence" : ""].filter(Boolean).join("; "),
            ...keys.map((k) => (x.r.m[k] ?? "") + ((x.r.b || []).includes(k) ? " (county)" : ""))])];
        const csv = "\ufeff" + lines.map((r) => r.map((v) => (typeof v === "number" ? String(v) : `"${String(v).replace(/"/g, '""')}"`)).join(",")).join("\r\n");
        const a = el("a", { href: URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" })), download: `screen_${st}_${type.replace(/\W+/g, "_")}_${word}.csv` });
        document.body.append(a); a.click(); a.remove();
      });
      out.replaceChildren(
        el("p", { class: "small", text: `${scored.length} ${word} in ${STATE_NAME[st]}${min ? ` with ${min},000+ residents` : ""}${inc ? `, median household income ${$("#sc-inc").selectedOptions[0].text}` : ""}${base && level !== "place" ? ` and ${base},000+ ${sz.word}` : ""}, ranked for ${type.toLowerCase()}. Click a column heading to sort.` }),
        el("div", { class: "tablewrap" }, el("table", { class: "loans screen" },
          el("thead", {}, el("tr", {}, el("th", { class: "num", text: "#" }), el("th", { text: "Place" }), sortTh("pop_k", "Population"),
            sz.k !== "pop_k" ? sortTh("size", sz.word.replace(/^./, (c) => c.toUpperCase())) : null,
            sortTh("fit", "Fit (0-100)"), ...show.map((k) => sortTh(k, meta.metrics[k].label)), el("th", { text: "" }))),
          el("tbody", {}, ...body))),
        el("div", { class: "sc-controls" }, more, dl),
        el("p", { class: "muted small", text: `Fit is the average of where each place falls within this list (0 = weakest, 100 = strongest) on: ${keys.map((k) => `${meta.metrics[k].label} (${dirOf(k) > 0 ? "higher is better" : "lower is better"})`).join("; ")}. A place needs at least ${need} of these to get a score.${shrunk.length ? ` Growth rates from small bases swing widely, so before ranking each growth rate is pulled toward the list average in proportion to size (${sz.word}; weight = size / (size + the list's median, ${med.toFixed(1)}K)); the table shows the actual figures.` : ""} Towns use their county's figure where the town has none (shown in italics), so towns in one county differ only on town-level figures. Rule-based screen, not a recommendation: it ranks only within this list, and the figures' periods are on each place's page.` }));
    };
    draw();
  }

  // footer source list, from the same manifest the CSV export uses
  function renderSources() {
    const box = $("#srclist");
    if (!box || !sourceList || !sourceList.sources) return;
    const used = sourceList.sources.filter((x) => !["off", "not used"].includes(x.status));
    const off = sourceList.sources.filter((x) => x.status === "off");
    const note = { cached: "cached", failed: "failed", rate_limited: "rate limited, cached", partial: "partly cached", "not pulled yet": "not pulled yet" };
    box.replaceChildren("Sources: ", ...used.flatMap((x, i) => [i ? "; " : "",
      el("a", { href: x.url, target: "_blank", rel: "noopener noreferrer", title: `${x.publisher}. Terms: ${x.licence}${x.as_of ? ". Latest period: " + x.as_of : ""}`, text: x.name }),
      note[x.status] ? ` (${note[x.status]} this refresh)` : ""]), ".",
      off.length ? ` Switched off pending licence sign-off: ${off.map((x) => x.name).join(", ")}.` : "");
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
    DataAPI.sources && DataAPI.sources().then((x) => { sourceList = x; renderSources(); });
    renderBlind();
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
