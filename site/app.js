(function () {
  const $ = (s) => document.querySelector(s);
  const q = $("#q"), list = $("#suggest");
  let columns = []; // location documents shown as columns, US always last
  let meta = null;
  let us = null;
  let timer = null;
  let active = -1;

  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") n.className = v; else if (k === "text") n.textContent = v; else n.setAttribute(k, v);
    }
    for (const k of kids) if (k != null) n.append(k);
    return n;
  };

  function fmt(metric, v) {
    if (v == null || Number.isNaN(v)) return "—";
    const m = meta.metrics[metric] || {};
    const unit = m.unit || "";
    const signed = /growth|change|momentum/i.test(m.label || "");
    const sign = (x, s) => (signed && x > 0 ? "+" : "") + s;
    const n1 = (x) => x.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    switch (unit) {
      case "%": return sign(v, n1(v) + "%");
      case "%/yr": return sign(v, n1(v) + "%/yr");
      case "pts": return sign(v, n1(v) + " pts");
      case "$": return "$" + Math.round(v).toLocaleString("en-US");
      case "$/month": return "$" + Math.round(v).toLocaleString("en-US") + "/mo";
      case "thousands": return n1(v) + "K";
      case "ratio": return v.toFixed(2);
      case "count": return Math.round(v).toLocaleString("en-US");
      case "days": return Math.round(v) + " days";
      case "months": return n1(v) + " mo";
      case "thousand sq ft": return Math.round(v).toLocaleString("en-US") + "K sf";
      default: return sign(v, n1(v));
    }
  }

  // ---------- search
  q.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const text = q.value.trim();
      if (text.length < 2) { list.hidden = true; return; }
      let hits = [];
      try { hits = await DataAPI.search(text); } catch (e) { hits = []; }
      list.replaceChildren(...hits.map((h, i) => {
        const tag = h.type === "place" ? "Town" : h.type === "county" ? "County" : "Metro";
        const li = el("li", { role: "option", "data-i": i },
          el("span", { class: "tag", text: tag }), el("span", { class: "nm", text: h.name }));
        const add = el("button", { type: "button", class: "add", text: "+ Compare" });
        add.addEventListener("mousedown", (ev) => { ev.preventDefault(); ev.stopPropagation(); pick(h, true); });
        li.append(add);
        li.addEventListener("mousedown", (ev) => { ev.preventDefault(); pick(h, false); });
        return li;
      }));
      if (!hits.length) list.replaceChildren(el("li", { class: "none", text: "No match. Try \"Town, ST\" or a county name." }));
      active = -1;
      list.hidden = false;
    }, 150);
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
    q.value = hit.name;
    const ids = hit.go || [hit.id];
    const docs = (await Promise.all(ids.map((id) => DataAPI.location(id).catch(() => null)))).filter(Boolean);
    const context = hit.type === "place"
      ? `${hit.name} is a town; shown here are the ${docs.length > 1 ? "county and metro" : "area"} it sits in.`
      : hit.type === "county" && docs.length > 1 ? `${hit.name} is part of the ${docs[1].name}.` : "";
    if (compare) {
      for (const d of docs) if (!columns.some((c) => c.id === d.id)) columns.push(d);
    } else {
      columns = docs;
      $("#context").textContent = context;
    }
    location.hash = "loc=" + columns.map((c) => c.id).join(",");
    render();
  }

  // ---------- table
  function render() {
    $("#empty").hidden = columns.length > 0;
    $("#result").hidden = columns.length === 0;
    if (!columns.length) return;
    $("#title").textContent = columns.map((c) => c.name).join(" · ");
    const cols = [...columns, us].filter(Boolean);
    const t = $("#table");
    const head = el("tr", {}, el("th", { text: "Metric" }),
      ...cols.map((c, i) => {
        const th = el("th", { class: "num" }, el("span", { text: c.name }));
        if (c !== us) {
          const x = el("button", { type: "button", class: "x", "aria-label": "Remove " + c.name, text: "×" });
          x.addEventListener("click", () => { columns.splice(i, 1); location.hash = "loc=" + columns.map((d) => d.id).join(","); render(); });
          th.append(x);
        }
        return th;
      }),
      el("th", { text: "Source" }));
    const body = [];
    for (const [section, keys] of meta.sections) {
      const present = keys.filter((k) => cols.some((c) => c.metrics[k]));
      if (!present.length) continue;
      body.push(el("tr", { class: "sec" }, el("th", { colspan: cols.length + 2, text: section })));
      for (const k of present) {
        const m = meta.metrics[k];
        const first = cols.map((c) => c.metrics[k]).find(Boolean);
        const tr = el("tr", {}, el("th", { scope: "row", text: m.label }));
        for (const c of cols) {
          const v = c.metrics[k];
          const td = el("td", { class: "num" + (c === us ? " us" : ""), text: v ? fmt(k, v.value) : "—" });
          if (v) td.title = v.period;
          tr.append(td);
        }
        const src = el("td", { class: "src" });
        const a = el("a", { href: (first && first.page) || m.page, target: "_blank", rel: "noopener noreferrer", text: m.source });
        src.append(a, el("div", { class: "muted small", text: first ? first.period : "" }));
        tr.append(src);
        body.push(tr);
      }
    }
    t.replaceChildren(el("thead", {}, head), el("tbody", {}, ...body));
  }

  $("#clear").addEventListener("click", () => { columns = []; location.hash = ""; $("#context").textContent = ""; q.value = ""; render(); });

  $("#csv").addEventListener("click", () => {
    const cols = [...columns, us].filter(Boolean);
    const rows = [["location", "metric", "label", "value", "unit", "period", "source", "source_page", "request"]];
    for (const c of cols) for (const [k, v] of Object.entries(c.metrics)) {
      const m = meta.metrics[k] || {};
      rows.push([c.name, k, m.label, v.value, m.unit, v.period, v.source, v.page, v.request]);
    }
    const csv = rows.map((r) => r.map((x) => `"${String(x ?? "").replace(/"/g, '""')}"`).join(",")).join("\n");
    const a = el("a", { href: URL.createObjectURL(new Blob([csv], { type: "text/csv" })), download: "market_lookup.csv" });
    document.body.append(a); a.click(); a.remove();
  });

  // ---------- start
  (async function init() {
    try {
      meta = await DataAPI.meta();
      us = await DataAPI.location("us");
    } catch (e) {
      $("#empty").replaceChildren(el("p", { text: "The data isn't available yet. If you're running this locally, build it first with pipeline/national.py." }));
      return;
    }
    $("#built").textContent = `Data built ${meta.built}.`;
    $("#blindlist").replaceChildren(...meta.blind_spots.map((b) => el("li", { text: b })));
    const m = location.hash.match(/loc=([^&]+)/);
    if (m) {
      const ids = m[1].split(",").filter((x) => /^[a-z]+-?\d*$/.test(x));
      columns = (await Promise.all(ids.map((id) => DataAPI.location(id).catch(() => null)))).filter(Boolean);
      render();
    }
  })();
})();
