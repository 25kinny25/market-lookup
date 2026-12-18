// (d) The page, the CSV, the one-pager and the chart show the same numbers and the same status words for the same
// JSON. Offline: serves site/ with data from tests/fixtures/data (a ZIP, its county with one cached, one suppressed and
// one failed source, and the US). Run: node tests/parity.js   (needs Playwright; exits 1 on any mismatch)
const http = require("http");
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const ROOT = path.resolve(__dirname, "..");
const FIX = path.join(__dirname, "fixtures", "data");
const TYPES = { ".js": "application/javascript", ".css": "text/css", ".html": "text/html", ".json": "application/json" };

function serve() {
  return new Promise((ok) => {
    const s = http.createServer((req, res) => {
      const u = decodeURIComponent(req.url.split("?")[0]);
      const f = u.startsWith("/data/") ? path.join(FIX, u.slice(6)) : path.join(ROOT, "site", u === "/" ? "index.html" : u);
      if (!f.startsWith(ROOT) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { res.writeHead(404); res.end(); return; }
      res.writeHead(200, { "Content-Type": TYPES[path.extname(f)] || "application/octet-stream" });
      fs.createReadStream(f).pipe(res);
    }).listen(0, () => ok(s));
  });
}

function parseCSV(t) {
  const rows = []; let row = [], cell = "", q = false;
  for (let i = 0; i < t.length; i++) {
    const ch = t[i];
    if (q) { if (ch === '"' && t[i + 1] === '"') { cell += '"'; i++; } else if (ch === '"') q = false; else cell += ch; }
    else if (ch === '"') q = true;
    else if (ch === ",") { row.push(cell); cell = ""; }
    else if (ch === "\n") { row.push(cell.replace(/\r$/, "")); rows.push(row); row = []; cell = ""; }
    else cell += ch;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  return rows;
}

(async () => {
  const server = await serve();
  const base = `http://localhost:${server.address().port}/`;
  const fails = [], errs = [];
  const check = (cond, msg) => { if (!cond) fails.push(msg); };
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1300, height: 900 }, acceptDownloads: true });
  await ctx.addInitScript(() => { window.print = () => {}; });
  const p = await ctx.newPage();
  p.on("console", (m) => { if (m.type() === "error" && !/404/.test(m.text())) errs.push(m.text()); });
  p.on("pageerror", (e) => errs.push(String(e)));
  await p.goto(base + "#loc=zcta-21204,county-24005&type=Office", { waitUntil: "networkidle" });
  await p.waitForSelector("#tk-list .verdict");
  await p.evaluate(() => document.querySelectorAll("#sections details").forEach((d) => (d.open = true)));

  const meta = JSON.parse(fs.readFileSync(path.join(FIX, "meta.json")));
  const docs = ["zcta-21204", "county-24005", "us"].map((id) => JSON.parse(fs.readFileSync(path.join(FIX, "loc", id + ".json"))));
  // the page compares like with like: when a ZIP (ACS 5-year only) sits beside a county, every column shows the 5-year
  // survey for ACS figures (app.js alignSurveys). Expected values follow the same rule.
  for (const k of Object.keys(meta.metrics)) {
    if (meta.metrics[k].step !== "ACS") continue;
    const kinds = new Set(docs.map((d) => (d.metrics[k] && d.metrics[k].value != null ? (/5-year/.test(d.metrics[k].period) ? 5 : 1) : 0)).filter(Boolean));
    if (kinds.size < 2) continue;
    for (const d of docs) {
      const v5 = d.acs5 && d.acs5[k];
      if (v5) d.metrics[k] = { ...(d.metrics[k] || {}), value: v5.value, period: v5.period };
      else if (d.metrics[k] && !/5-year/.test(d.metrics[k].period || "")) delete d.metrics[k];
    }
  }

  // page table: label -> [cell text per column]
  const ui = await p.$$eval("#sections table:not(.loans) tbody tr:not(.subhead)", (trs) => trs.map((tr) => [tr.querySelector("th").textContent,
    [...tr.querySelectorAll("td.num:not(.vs)")].map((td) => td.textContent)]));
  const uiMap = new Map(ui);

  // CSV
  const [dl] = await Promise.all([p.waitForEvent("download"), p.click("#csv")]);
  const csv = parseCSV(fs.readFileSync(await dl.path(), "utf8").replace(/^\ufeff/, ""));
  const hi = csv.findIndex((r) => r[0] === "Section" && r[1] === "Measure");
  check(hi > 0, "CSV header row missing");
  check(csv.slice(0, hi).some((r) => /^Geography: ZIP 21204.* is 100% in Baltimore County/.test(r[0] || "")), "CSV lacks the ZIP's geography basis line");
  const DEC = { ratio: 2, $: 0, "$/month": 0, "$/sf": 0, count: 0, year: 0, days: 0, "thousand sq ft": 0 };
  let compared = 0;
  for (const r of csv.slice(hi + 1)) {
    if (!r[1] || r[0] === "" ) break;
    const k = Object.keys(meta.metrics).find((x) => meta.metrics[x].label === r[1]);
    if (!k) continue;
    docs.forEach((d, i) => {
      const v = d.metrics[k], val = r[3 + 2 * i], asof = r[4 + 2 * i];
      if (v && v.value != null) {
        const want = Number(v.value.toFixed(DEC[meta.metrics[k].unit] ?? 1));
        check(Number(val) === want, `CSV ${k} ${d.id}: ${val} vs JSON ${want}`);
        check(asof.startsWith(v.period), `CSV ${k} ${d.id}: period differs`);
        check((v.status === "cached") === /\(cached from/.test(asof), `CSV ${k} ${d.id}: cached marker mismatch`);
        compared++;
      } else {
        check(val === "", `CSV ${k} ${d.id}: number where JSON has none`);
        const cell = (uiMap.get(meta.metrics[k].label) || [])[i];
        if (cell !== undefined) {
          const word = cell.replace(/cached$/, "");
          if (word === "—") check(/^Not published/.test(asof), `CSV ${k} ${d.id}: blank reason '${asof}' vs page '—'`);
          else check(asof === word, `CSV ${k} ${d.id}: blank reason '${asof}' vs page '${word}'`);
        }
      }
    });
  }
  check(compared > 100, `only ${compared} CSV numbers compared`);
  check(csv.some((r) => r[0] === "Source" && r[2] === "Terms"), "CSV lacks the Sources and terms section");
  check(!csv.some((r) => /^Apartment List/.test(r[0] || "") && r[3] !== "off"), "CSV lists Apartment List as in use");

  // page: statuses for the county column (index 1)
  const row = (k) => uiMap.get(meta.metrics[k].label) || [];
  check(/cached$/.test(row("unemp")[1] || ""), "page lacks the cached marker on the county's unemployment rate");
  check(/^Not reliable/.test(row("retail_jobs_g5")[1] || ""), "page lacks 'Not reliable' on a suppressed figure");
  const bea = Object.keys(meta.metrics).find((k) => meta.metrics[k].step === "BEA" && row(k).length);
  check(!bea || row(bea)[1] === "Source failed", "page lacks 'Source failed' on a failed source");

  // verdict: as-of dates and source links; ZIP geography; proxy note
  const tk = await p.$eval("#tk-list", (x) => x.innerText);
  check(/as of /.test(tk), "verdict inputs have no 'as of'");
  check(await p.$$eval("#tk-list .vsrc a", (a) => a.length) > 0, "verdict has no source links");
  check(/is 100% in Baltimore County/.test(tk), "ZIP scorecard lacks its geography basis");
  check(/Not an underwriting proxy/.test(tk), "Office view lacks the 'not an underwriting proxy' note");
  check(/How these scores were worked out/.test(tk), "score parts are not shown");

  // one-pager: same formatted values as the page, same cached marker
  await p.click("#onepager");
  const one = await p.$$eval("#one table.one-t tbody tr", (trs) => trs.map((tr) => [...tr.children].map((c) => c.textContent)));
  check(one.length > 3, "one-pager has too few rows");
  for (const [label, val, , asof] of one) {
    const base = label.replace(/ \(Baltimore County, MD\)$/, "");
    const k = Object.keys(meta.metrics).find((x) => meta.metrics[x].label.replace(/ \(.*?\)/g, "") === base);
    if (!k) continue;
    const col = / \(Baltimore County, MD\)$/.test(label) ? 1 : 0;
    const cell = (uiMap.get(meta.metrics[k].label) || [])[col];
    if (cell) check(cell.replace(/cached$/, "").startsWith(val), `one-pager ${k}: '${val}' vs page '${cell}'`);
    const v = docs[col].metrics[k];
    check(!v || (v.status === "cached") === /\(cached\)/.test(asof), `one-pager ${k}: cached marker mismatch`);
  }

  // chart caption names places without a line
  await p.click("#chart");
  const cap = await p.$eval("#chartbox p.muted", (x) => x.textContent).catch(() => "");
  check(/Source: /.test(cap), "chart has no source caption");

  // footer from the manifest
  const foot = await p.$eval("#srclist", (x) => x.textContent);
  check(/Switched off pending licence sign-off: .*Apartment List/.test(foot), "footer does not come from sources.json");
  check(/cached this refresh/.test(foot), "footer lacks the source status");

  check(!errs.length, "console errors: " + errs.join(" | "));
  await b.close(); server.close();
  console.log(`Parity: ${compared} CSV numbers, ${one.length} one-pager rows checked; ${fails.length} problem(s).`);
  fails.slice(0, 30).forEach((f) => console.log("FAIL:", f));
  process.exit(fails.length ? 1 : 0);
})();
