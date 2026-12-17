"""Securitized commercial mortgages (CMBS) from SEC EDGAR, for the national build.

Every public CMBS trust files Form ABS-EE each month with an EX-102 XML exhibit: one record per loan and,
inside it, one per property, with the property's county, ZIP, type, occupancy, net operating income and debt
service coverage, the loan balance and its payment status. This module:

  1. lists ABS-EE filings from the EDGAR full index for the last two quarters,
  2. keeps the latest filing per trust filed in the last 75 days,
  3. reads each exhibit's first bytes and keeps only CMBS ones (the XML namespace says so),
  4. places every property in a county (by the county name it reports, else by its city),
  5. summarises each county, metro and the US, and lists the largest loans.

The SEC asks automated clients to identify themselves with a contact email (User-Agent). It is read from the
SEC_CONTACT environment variable (a GitHub repository variable); without it this source is skipped.
Downloaded exhibits are cached by accession number: a filing never changes, so later runs fetch only new ones.
"""
import csv
import io
import json
import os
import re
import time
import xml.etree.ElementTree as ET

import market_pull as M
import market_sources as S

SEC = "https://www.sec.gov"
PAGE = "https://www.sec.gov/edgar/search/#/forms=ABS-EE"
TYPES = {"OF": "Office", "RT": "Retail", "IN": "Industrial", "WH": "Industrial", "MF": "Multifamily", "LO": "Hotel",
         "MU": "Mixed use", "SS": "Self storage", "HC": "Healthcare", "MH": "Manufactured housing", "CH": "Cooperative housing",
         "SE": "Securities", "ZZ": "Other", "98": "Other"}
DELINQUENT = {"1", "2", "3", "5", "6"}  # 30+ days late, or a matured balloon not paid off
STATUS = {"0": "Current", "A": "In grace period", "B": "Late, under 30 days", "1": "30-59 days late", "2": "60-89 days late",
          "3": "90-119 days late", "4": "Matured, performing", "5": "Matured, not paid off", "6": "120+ days late"}
NOT_CMBS = re.compile(r"auto|car |vehicle|lease|receivable|equipment|card|student|truck|motorcycle|boat|rv |"
                      r"timeshare|solar|floorplan|fleet", re.I)

METRICS = {
    "cmbs_n": ("Properties backing securitized (CMBS) loans", "count", "SEC EDGAR CMBS filings (Form ABS-EE)", PAGE),
    "cmbs_bal": ("Securitized (CMBS) loan balance on those properties", "$", "SEC EDGAR CMBS filings (Form ABS-EE)", PAGE),
    "cmbs_office_bal": ("Office share of CMBS loan balance", "%", "SEC EDGAR CMBS filings (Form ABS-EE)", PAGE),
    "cmbs_dlq": ("CMBS balance 30+ days delinquent or past maturity", "%", "SEC EDGAR CMBS filings (Form ABS-EE)", PAGE),
    "cmbs_low_dscr": ("CMBS balance with debt coverage under 1.0x (income doesn't cover payments)", "%",
                      "SEC EDGAR CMBS filings (Form ABS-EE)", PAGE),
    "cmbs_office_occ": ("Average occupancy of CMBS-financed office buildings", "%", "SEC EDGAR CMBS filings (Form ABS-EE)", PAGE),
    "cmbs_retail_occ": ("Average occupancy of CMBS-financed retail properties", "%", "SEC EDGAR CMBS filings (Form ABS-EE)", PAGE),
}
MIN_LOANS, MIN_BAL = 5, 25_000_000  # below either, percentages and averages are hidden (one loan would be 0% or 100%)
BETTER = {"cmbs_dlq": -1, "cmbs_low_dscr": -1, "cmbs_office_occ": 1, "cmbs_retail_occ": 1}
SECTION = ("Securitized commercial loans (CMBS)", list(METRICS))


def register():
    M.METRICS.update(METRICS)


def _norm_county(name):
    n = (name or "").lower().replace("saint ", "st ").replace("st. ", "st ").replace("'", "").strip()
    city = " city" in n and "county" not in n
    n = re.sub(r"\b(county|parish|borough|census area|city and borough|municipality|municipio|city)\b", "", n)
    return re.sub(r"[^a-z ]", "", n).strip() + (" city" if city else "")


class CMBS:
    def __init__(self, county_rows):
        self.props = {}  # county fips -> [property dicts]
        self.period = None
        self.n_trusts = 0
        contact = (os.environ.get("SEC_CONTACT") or "").strip()
        if "@" not in contact:
            M.log("CMBS: no SEC_CONTACT email set (GitHub repository variable); the SEC requires one, so CMBS is skipped")
            return
        self.ua = {"User-Agent": f"Market lookup research tool {contact}", "Accept-Encoding": "identity"}
        self._county_map(county_rows)
        filings = self._latest_filings()
        kept, skipped = 0, 0
        for f in filings:
            try:
                n = self._read_filing(f)
            except Exception as e:  # noqa: BLE001  one bad filing never stops the rest
                M.log(f"CMBS: {f['name']} ({f['acc']}) could not be read: {e}")
                n = None
            if n is None:
                skipped += 1
            else:
                kept += 1
        self.n_trusts = kept
        total = sum(len(v) for v in self.props.values())
        M.log(f"CMBS: {kept} CMBS trusts read ({skipped} other ABS filings skipped), {total} properties placed in "
              f"{len(self.props)} counties, {self.unplaced} not placed; data through {self.period}")

    # ------------------------------------------------------------------ helpers
    def _get(self, url, name=None, days=3650, rng=None):
        time.sleep(0.12)  # stay under the SEC's 10 requests a second
        if name and not rng:
            p = M.CACHE / name
            if p.exists() and p.stat().st_size > 0:
                return p.read_bytes()
        h = dict(self.ua)
        if rng:
            h["Range"] = f"bytes=0-{rng}"
        status, body = M.http(url, headers=h, tries=3, timeout=300)
        if status not in (200, 206) or not body:
            return None
        if name and not rng:
            M.CACHE.mkdir(exist_ok=True)
            (M.CACHE / name).write_bytes(body)
        return body

    def _county_map(self, county_rows):
        self.by_name, self.by_city = {}, {}
        for r in county_rows:
            if r.get("SUMLEV") != "050":
                continue
            st = M.FIPS_TO_ABBR.get(r["STATE"].zfill(2))
            code = r["STATE"].zfill(2) + r["COUNTY"].zfill(3)
            self.by_name[(st, _norm_county(r["CTYNAME"]))] = code
        for abbr, (fips, _) in M.STATES.items():
            url = f"https://www2.census.gov/geo/docs/reference/codes2020/place_by_cou/st{fips}_{abbr.lower()}_place_by_county2020.txt"
            body = M.cached(url, f"place_by_county_{fips}.txt", 3650)
            for r in csv.DictReader(io.StringIO((body or b"").decode("latin-1")), delimiter="|"):
                if r.get("PLACENAME"):
                    city = S.PLACE_SUFFIX.sub("", r["PLACENAME"]).strip().lower()
                    self.by_city.setdefault((abbr, city), fips + r["COUNTYFP"].zfill(3))  # first county of a split city
        self.unplaced = 0
        # ZIP -> county from the Census ZCTA-to-county file (the county holding most of the ZIP's land)
        self.by_zip = {}
        url = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_county20_natl.txt"
        body = M.cached(url, "zcta_county_2020.txt", 3650)
        best = {}
        for r in csv.DictReader(io.StringIO((body or b"").decode("utf-8-sig", "replace")), delimiter="|"):
            z, c, a = r.get("GEOID_ZCTA5_20"), r.get("GEOID_COUNTY_20"), M.num(r.get("AREALAND_PART")) or 0
            if z and c and a > best.get(z, (0, None))[0]:
                best[z] = (a, c)
        self.by_zip = {z: c for z, (a, c) in best.items()}
        M.log(f"CMBS: ZIP-to-county file {'loaded, ' + str(len(self.by_zip)) + ' ZIPs' if self.by_zip else 'not available; using county names'}")

    def _place(self, state, county, city, zipc=""):
        z = re.sub(r"\D", "", zipc or "")[:5]
        if len(z) == 5 and z in self.by_zip:
            return self.by_zip[z]  # the ZIP is the most reliable field: county names are typed by hand
        st = (state or "").strip().upper()
        code = self.by_name.get((st, _norm_county(county)))
        if not code and county and "city" not in county.lower():
            code = self.by_name.get((st, _norm_county(county + " city")))
        if not code:
            code = self.by_city.get((st, (city or "").strip().lower()))
        return code

    def _latest_filings(self):
        """The newest ABS-EE per filer over the last 75 days, from the EDGAR full index."""
        rows = []
        y, q = M.NOW.year, (M.NOW.month - 1) // 3 + 1
        for _ in range(2):
            url = f"{SEC}/Archives/edgar/full-index/{y}/QTR{q}/form.idx"
            body = self._get(url, f"edgar_form_{y}Q{q}.idx", rng=None) if (y, q) != (M.NOW.year, (M.NOW.month - 1) // 3 + 1) \
                else self._get(url)  # the current quarter's index grows daily: never cached
            for line in (body or b"").decode("latin-1").splitlines():
                if line.startswith("ABS-EE "):
                    parts = re.split(r"\s{2,}", line.strip())
                    if len(parts) >= 5:
                        rows.append({"form": parts[0], "name": parts[1], "cik": parts[2], "date": parts[3], "path": parts[4]})
            q -= 1
            if q == 0:
                y, q = y - 1, 4
        cutoff = (M.NOW - M.dt.timedelta(days=75)).strftime("%Y-%m-%d")
        latest = {}
        for r in rows:
            if r["date"] >= cutoff and not NOT_CMBS.search(r["name"]) and r["date"] >= latest.get(r["cik"], {}).get("date", ""):
                latest[r["cik"]] = r
        out = []
        for r in latest.values():
            m = re.search(r"(\d{10}-\d{2}-\d{6})", r["path"])
            if m:
                r["acc"] = m.group(1)
                out.append(r)
        M.log(f"CMBS: {len(rows)} ABS-EE filings in the index, {len(out)} recent filers to check")
        return out

    def _read_filing(self, f):
        acc = f["acc"].replace("-", "")
        base = f"{SEC}/Archives/edgar/data/{int(f['cik'])}/{acc}"
        idx = self._get(f"{base}/index.json", f"edgar_idx_{acc}.json")
        items = json.loads(idx or b"{}").get("directory", {}).get("item", [])
        xmls = [i for i in items if i.get("name", "").lower().endswith(".xml")]
        ex = [i for i in xmls if "102" in i["name"]] or sorted(xmls, key=lambda i: -int(i.get("size") or 0))[:1]
        if not ex:
            return None
        url = f"{base}/{ex[0]['name']}"
        head = self._get(url, rng=4095) or b""
        if b"absee/cmbs" not in head:
            return None  # an auto, equipment or other ABS trust
        size = int(ex[0].get("size") or 0)
        if size > 200_000_000:
            M.log(f"CMBS: {f['name']} exhibit is {size / 1e6:.0f} MB; skipped")
            return None
        body = self._get(url, f"edgar_ex102_{acc}.xml")
        if not body:
            return None
        self._parse(body, f)
        return True

    def _parse(self, body, f):
        root = ET.fromstring(body)
        strip = lambda t: t.split("}", 1)[-1]
        for asset in root.iter():
            if strip(asset.tag) != "assets":
                continue
            loan, props = {}, []
            for ch in asset:
                tag = strip(ch.tag)
                if tag == "property":
                    props.append({strip(x.tag): " ".join((x.text or "").split()) for x in ch})
                else:
                    loan[tag] = (ch.text or "").strip()
            bal = M.num(loan.get("reportPeriodEndActualBalanceAmount")) or M.num(loan.get("reportPeriodEndScheduledLoanBalanceAmount"))
            if not bal or bal <= 0 or not props:
                continue  # paid off, liquidated or no property detail
            end = loan.get("reportingPeriodEndDate", "")
            if re.match(r"\d\d-\d\d-\d{4}", end):
                iso = f"{end[6:]}-{end[:2]}-{end[3:5]}"
                self.period = max(self.period or iso, iso)
            vals = [M.num(p.get("valuationSecuritizationAmount")) or 0 for p in props]
            tot = sum(vals)
            status = loan.get("paymentStatusLoanCode", "")
            for p, v in zip(props, vals):
                share = v / tot if tot else 1 / len(props)
                code = self._place(p.get("propertyState"), p.get("propertyCounty"), p.get("propertyCity"), p.get("propertyZip"))
                if not code:
                    self.unplaced += 1
                    continue
                occ = M.num(p.get("mostRecentPhysicalOccupancyPercentage"))
                dscr = M.num(p.get("mostRecentDebtServiceCoverageNetOperatingIncomePercentage"))
                self.props.setdefault(code, []).append({
                    "name": p.get("propertyName", "")[:80], "city": p.get("propertyCity", ""),
                    "type": TYPES.get(p.get("propertyTypeCode", ""), p.get("propertyTypeCode", "") or "Other"),
                    "bal": bal * share, "occ": occ * 100 if occ is not None and occ <= 1.5 else occ,
                    "dscr": dscr, "status": status, "tenant": p.get("largestTenant", "")[:60],
                    "trust": f["name"][:60], "filed": f["date"], "url": f"{SEC}/Archives/edgar/data/{int(f['cik'])}/"
                                                                       f"{f['acc'].replace('-', '')}/"})

    # ------------------------------------------------------------------ per location
    def metrics(self, g, add):
        if not self.props:
            return None
        counties = [g.code] if g.level == "county" else list(getattr(g, "counties", [])) if g.level == "cbsa" else \
            list(self.props) if g.level == "us" else []
        return self.summarise([p for c in counties for p in self.props.get(c, [])], add, g.level)

    def town(self, name, state_fips, add):
        """Properties whose reported city is this town (in its state)."""
        if not self.props:
            return None
        nm = name.split(",")[0].strip().lower()
        ps = [p for c, lst in self.props.items() if c[:2] == state_fips for p in lst if p["city"].strip().lower() == nm]
        return self.summarise(ps, add, "place")

    def summarise(self, raw, add, level):
        # one property can back pieces of the same loan in several trusts (pari passu notes): count it once
        merged = {}
        for p in raw:
            if True:
                k = (p["name"].strip().lower(), p["city"].strip().lower(), p["type"])
                if k in merged and p["name"].strip():
                    m = merged[k]
                    m["bal"] += p["bal"]
                    m["trust"] += "; " + p["trust"]
                    if p["status"] in DELINQUENT:
                        m["status"] = p["status"]
                else:
                    merged[k if p["name"].strip() else (id(p),)] = dict(p)
        ps = list(merged.values())
        per = f"loans reported through {self.period} by {self.n_trusts} CMBS trusts"
        add("cmbs_n", len(ps), per, PAGE)
        if not ps:
            return []
        bal = sum(p["bal"] for p in ps)
        add("cmbs_bal", bal, per, PAGE)
        small = len(ps) < MIN_LOANS or bal < MIN_BAL
        if small and level != "us":
            pass  # too few loans: shares and averages would swing on one property, so only counts and the list are shown
        elif bal:
            add("cmbs_office_bal", sum(p["bal"] for p in ps if p["type"] == "Office") / bal * 100, per, PAGE)
            add("cmbs_dlq", sum(p["bal"] for p in ps if p["status"] in DELINQUENT) / bal * 100, per, PAGE)
            with_dscr = [p for p in ps if p["dscr"] is not None]
            b2 = sum(p["bal"] for p in with_dscr)
            if b2 and len(with_dscr) >= MIN_LOANS:
                add("cmbs_low_dscr", sum(p["bal"] for p in with_dscr if p["dscr"] < 1.0) / b2 * 100, per, PAGE)
        for t, key in (("Office", "cmbs_office_occ"), ("Retail", "cmbs_retail_occ")):
            if small and level != "us":
                break
            xs = [p for p in ps if p["type"] == t and p["occ"] is not None]
            w = sum(p["bal"] for p in xs)
            if len(xs) >= MIN_LOANS and w:
                add(key, sum(p["occ"] * p["bal"] for p in xs) / w, per + f" ({len(xs)} properties, weighted by loan balance)", PAGE)
        if level == "us":
            return None
        top = sorted(ps, key=lambda p: -p["bal"])[:15]
        return [{"name": p["name"], "city": p["city"], "type": p["type"], "bal": round(p["bal"]),
                 "occ": None if p["occ"] is None else round(p["occ"], 1),
                 "dscr": None if p["dscr"] is None else round(p["dscr"], 2),
                 "status": STATUS.get(p["status"], p["status"] or "Not reported"), "tenant": p["tenant"],
                 "trust": p["trust"], "url": p["url"]} for p in top]
