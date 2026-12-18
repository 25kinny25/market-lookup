"""Company-published market data (Zillow Research, Redfin Data Center, Apartment List) and
GSA's inventory of federal leases.

Each company publishes national files (every metro, every county) for free download. We
download each file once, keep only what we use, and look up a location by its CBSA or county
code (or, where a file has no codes, by its name). Every figure keeps a link to the company's
own data page.

Terms (checked Dec 2026; see sources.json):
- Zillow Research: free for public use with clear attribution to Zillow. On by default.
- Redfin Data Center: "non-commercial purposes only, with attribution". OFF by default: this site is used for
  brokerage work, so turning it on needs a sign-off that the use is non-commercial.
- Apartment List: its site terms allow personal, non-commercial use only and bar redistribution; the research
  CSVs carry no separate licence. OFF by default for the same reason.
- GSA's lease inventory is a federal public dataset and is always on.
COMPANY_SOURCES (repository variable or environment) picks the company feeds: empty or "on" = zillow only,
"off" = none, or a comma list such as "zillow,redfin,apartmentlist" once their terms are cleared.
"""
import csv
import io
import json
import os
import re
import sys

import market_pull as M

csv.field_size_limit(min(sys.maxsize, 2**31 - 1))

ZILLOW_PAGE = "https://www.zillow.com/research/data/"
REDFIN_PAGE = "https://www.redfin.com/news/data-center/"
APTLIST_PAGE = "https://www.apartmentlist.com/research/category/data-rent-estimates"

ZILLOW = "https://files.zillowstatic.com/research/public_csvs"
ZILLOW_FILES = {  # key: (folder, metro file, county file)
    "zhvi": ("zhvi", "Metro_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv",
             "County_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv"),
    "zori": ("zori", "Metro_zori_uc_sfrcondomfr_sm_month.csv", "County_zori_uc_sfrcondomfr_sm_month.csv"),
}
REDFIN = "https://redfin-public-data.s3.us-west-2.amazonaws.com/redfin_data_center"
REDFIN_FILES = {"cbsa": "housing_market/monthly/all_metros.csv",
                "county": "housing_market/monthly/all_counties.csv",
                "us": "housing_market/monthly/country.csv"}
REDFIN_COLS = {  # our key: Redfin column (non-seasonally-adjusted rows)
    "price": "MEDIAN SALE PRICE NSA ($)", "price_yoy": "MEDIAN SALE PRICE NSA YOY (%)",
    "dom": "MEDIAN DAYS ON MARKET (DAYS)", "supply": "MONTHS OF SUPPLY",
    "stl": "AVERAGE SALE TO LIST RATIO (%)", "inv_yoy": "INVENTORY YOY (%)",
    "sold_yoy": "HOMES SOLD YOY (%)", "sold": "HOMES SOLD NSA",
}
REDFIN_SOLD_ALT = ("HOMES SOLD", "HOMES SOLD NSA (#)")
MIN_REDFIN_SALES = 20  # fewer homes sold in the month: medians, ratios and year-over-year changes are noise

METRICS = {
    "zhvi": ("Typical home value (Zillow Home Value Index)", "$", "Zillow Research (ZHVI)", ZILLOW_PAGE),
    "zhvi_g1": ("Typical home value change, 12 months (Zillow)", "%", "Zillow Research (ZHVI)", ZILLOW_PAGE),
    "zhvi_cagr5": ("Typical home value growth per year (CAGR), 5 years (Zillow)", "%/yr", "Zillow Research (ZHVI)", ZILLOW_PAGE),
    "zhvi_g10": ("Typical home value change, 10 years (Zillow)", "%", "Zillow Research (ZHVI)", ZILLOW_PAGE),
    "zori": ("Typical asking rent, all rentals (Zillow Observed Rent Index)", "$/month", "Zillow Research (ZORI)", ZILLOW_PAGE),
    "zori_g1": ("Typical asking rent change, 12 months (Zillow)", "%", "Zillow Research (ZORI)", ZILLOW_PAGE),
    "zori_cagr5": ("Typical asking rent growth per year (CAGR), 5 years (Zillow)", "%/yr", "Zillow Research (ZORI)", ZILLOW_PAGE),
    "rf_price": ("Median home sale price (Redfin)", "$", "Redfin Data Center", REDFIN_PAGE),
    "rf_price_g1": ("Median home sale price change, 12 months (Redfin)", "%", "Redfin Data Center", REDFIN_PAGE),
    "rf_sold_g1": ("Homes sold, change over 12 months (Redfin)", "%", "Redfin Data Center", REDFIN_PAGE),
    "rf_dom": ("Median days on market (Redfin)", "days", "Redfin Data Center", REDFIN_PAGE),
    "rf_supply": ("Months of supply (Redfin)", "months", "Redfin Data Center", REDFIN_PAGE),
    "rf_sale_to_list": ("Average sale-to-list price ratio (Redfin)", "%", "Redfin Data Center", REDFIN_PAGE),
    "rf_inventory_g1": ("Homes for sale, change over 12 months (Redfin)", "%", "Redfin Data Center", REDFIN_PAGE),
    "al_rent": ("Apartment rent estimate, all unit sizes (Apartment List)", "$/month", "Apartment List Rent Estimates", APTLIST_PAGE),
    "al_rent_g1": ("Apartment rent change, 12 months (Apartment List)", "%", "Apartment List Rent Estimates", APTLIST_PAGE),
    "al_vacancy": ("Apartment vacancy index (Apartment List)", "%", "Apartment List Vacancy Index", APTLIST_PAGE),
    "al_vacancy_chg": ("Apartment vacancy index change, 12 months (Apartment List)", "pts", "Apartment List Vacancy Index", APTLIST_PAGE),
}
METRICS.update({
    "fed_leases": ("Federal government leases (GSA)", "count", "GSA Inventory of Owned and Leased Properties", "https://www.iolp.gsa.gov/iolp/"),
    "fed_lease_ksf": ("Federally leased space (GSA)", "thousand sq ft", "GSA Inventory of Owned and Leased Properties", "https://www.iolp.gsa.gov/iolp/"),
    "fed_lease_exp24_ksf": ("Federally leased space expiring within 24 months", "thousand sq ft", "GSA Inventory of Owned and Leased Properties", "https://www.iolp.gsa.gov/iolp/"),
    "fed_lease_exp24_share": ("Share of federally leased space expiring within 24 months", "%", "GSA Inventory of Owned and Leased Properties", "https://www.iolp.gsa.gov/iolp/"),
})
SECTION = ("Market data from Zillow, Redfin and Apartment List", [k for k in METRICS if not k.startswith("fed_")])
FED_SECTION = ("Federal government leases (GSA)", [k for k in METRICS if k.startswith("fed_")])
RANGES = {"zhvi": (60000, 2000000), "zhvi_g1": (-20, 25), "zori": (600, 5000), "zori_g1": (-15, 20),
          "rf_price": (60000, 2500000), "rf_dom": (5, 200), "rf_supply": (0.5, 15), "rf_sale_to_list": (90, 108),
          "al_rent": (600, 5000), "al_vacancy": (1, 15)}


OWNERS = {"zillow": ("zhvi", "zori"), "redfin": ("rf_",), "apartmentlist": ("al_",)}
DEFAULT = {"zillow", "redfin", "apartmentlist"}  # Redfin and Apartment List on by owner sign-off, Dec 18 2026 (see sources.json)


def enabled_set():
    v = os.environ.get("COMPANY_SOURCES", "")
    if not v:
        import configparser
        cfg = configparser.ConfigParser()
        cfg.read(M.HERE / "config.ini")
        v = cfg.get("options", "company_sources", fallback="on") if cfg.has_section("options") else "on"
    v = v.strip().lower()
    if v in ("", "on", "yes", "true", "1"):
        return set(DEFAULT)
    if v in ("off", "no", "false", "0"):
        return set()
    if v == "all":
        return set(OWNERS)
    return {x.strip().replace(" ", "") for x in v.split(",") if x.strip().replace(" ", "") in OWNERS}


def enabled():
    return True  # GSA (public) always runs; company feeds are picked by enabled_set()


def _owner(k):
    return next((o for o, pre in OWNERS.items() if k.startswith(pre)), "gsa")


def register():
    """Add the metrics of the enabled feeds to market_pull's tables so its outputs and checks know them."""
    on = enabled_set() | {"gsa"}
    M.METRICS.update({k: v for k, v in METRICS.items() if _owner(k) in on})
    M.RANGES.update({k: v for k, v in RANGES.items() if _owner(k) in on})
    M.log(f"Company feeds on: {', '.join(sorted(enabled_set())) or 'none'} (GSA always on)")


def _download(url, name, days=7):
    body = M.cached(url, name, days)
    if not body:
        M.log(f"Could not download {url}")
    return body


def _text(body):
    return io.StringIO(body.decode("utf-8-sig", errors="replace"))


def _norm(s):
    s = s.lower().replace("saint ", "st. ").replace("st ", "st. ")
    return re.sub(r"[^a-z0-9.]+", " ", s).strip()


def county_key(geo):
    """('baltimore county', 'MD') for any of our county names."""
    nm = geo.name.split(",")[0]
    return _norm(nm), M.FIPS_TO_ABBR.get(geo.code[:2], "")


def metro_key(name):
    """'Baltimore-Columbia-Towson, MD Metro Area' -> ('baltimore', 'MD'): the convention Zillow uses."""
    city, _, st = name.partition(",")
    st = st.replace("Metro Area", "").replace("Micro Area", "").replace("metro area", "").strip()
    return _norm(city.split("-")[0].split("/")[0]), st.split("-")[0].strip()[:2].upper()


def _series_metrics(add, pts, key, url, period_fmt=lambda d: d[:7]):
    """Level, 12-month change and 5-year CAGR from monthly (date, value) points."""
    pts = [(d, v) for d, v in sorted(pts) if v is not None]
    if not pts:
        return
    d, v = pts[-1]
    add(key, v, period_fmt(d), url)
    by = dict(pts)
    y, m = int(d[:4]), d[5:7]
    a1 = next((by[k] for k in by if k.startswith(f"{y-1}-{m}")), None)
    a5 = next((by[k] for k in by if k.startswith(f"{y-5}-{m}")), None)
    if a1:
        add(f"{key}_g1", M.pct(v, a1), f"{period_fmt(d)}, 12 months", url)
    if a5 and f"{key}_cagr5" in METRICS:
        add(f"{key}_cagr5", M.cagr(v, a5, 5), f"{period_fmt(d)}, 5 years", url)
    a10 = next((by[k] for k in by if k.startswith(f"{y-10}-{m}")), None)
    if a10 and f"{key}_g10" in METRICS:
        add(f"{key}_g10", M.pct(v, a10), f"{y-10}-{m} to {period_fmt(d)}", url)


# --------------------------------------------------------------------------- Zillow

class Zillow:
    def __init__(self):
        self.data = {}  # (kind, level) -> {"by_code": {}, "by_name": {}, "us": pts}

    def table(self, kind, level):
        k = (kind, level)
        if k in self.data:
            return self.data[k]
        folder, metro_f, county_f = ZILLOW_FILES[kind]
        fname = metro_f if level in ("cbsa", "us") else county_f
        url = f"{ZILLOW}/{folder}/{fname}"
        out = {"by_code": {}, "by_name": {}, "us": None, "url": url}
        body = _download(url, f"zillow_{fname}")
        if body:
            r = csv.reader(_text(body))
            hdr = next(r)
            dates = [(i, h) for i, h in enumerate(hdr) if re.match(r"\d{4}-\d{2}-\d{2}$", h)]
            col = {h: i for i, h in enumerate(hdr)}
            for row in r:
                pts = [(h, M.num(row[i])) for i, h in dates if i < len(row) and M.num(row[i]) is not None]
                rtype = row[col["RegionType"]].lower() if "RegionType" in col else ""
                if rtype == "country":
                    out["us"] = pts
                elif level == "county" and "StateCodeFIPS" in col:
                    fips = row[col["StateCodeFIPS"]].zfill(2) + row[col["MunicipalCodeFIPS"]].zfill(3)
                    out["by_code"][fips] = pts
                elif level != "county":
                    out["by_name"][metro_key(row[col["RegionName"]])] = pts
            M.log(f"Zillow {kind.upper()} {level if level != 'us' else 'cbsa'}: {len(out['by_code']) + len(out['by_name'])} areas")
        self.data[k] = out
        return out

    def metrics(self, geo, add):
        for kind in ("zhvi", "zori"):
            t = self.table(kind, "county" if geo.level == "county" else "cbsa")
            if geo.level == "us":
                pts = t["us"]
            elif geo.level == "county":
                pts = t["by_code"].get(geo.code)
            else:
                pts = t["by_name"].get(metro_key(geo.name))
            if pts:
                _series_metrics(add, pts, kind, ZILLOW_PAGE)
                M.ts_add(geo, f"{kind} (Zillow)", pts[-72:], "Zillow Research")


# --------------------------------------------------------------------------- Redfin

class Redfin:
    def __init__(self):
        self.data = {}

    def table(self, level):
        if level in self.data:
            return self.data[level]
        url = f"{REDFIN}/{REDFIN_FILES[level]}"
        out = {}  # key -> {period: {col: value}}
        body = _download(url, "redfin_" + REDFIN_FILES[level].replace("/", "_"))
        if body:
            for row in csv.DictReader(_text(body)):
                if row.get("IS SEASONALLY ADJUSTED", "").lower() != "false":
                    continue
                if level == "cbsa":
                    key = (row.get("REGION ID") or "").strip().zfill(5)
                elif level == "county":
                    nm, _, st = (row.get("REGION NAME") or "").rpartition(",")
                    key = (_norm(nm), st.strip().upper())
                else:
                    key = "us"
                vals = {k: M.num(row.get(c)) for k, c in REDFIN_COLS.items()}
                if vals["sold"] is None:
                    vals["sold"] = next((M.num(row.get(c)) for c in REDFIN_SOLD_ALT if row.get(c) not in (None, "")), None)
                out.setdefault(key, {})[row.get("PERIOD BEGIN", "")] = vals
            M.log(f"Redfin {level}: {len(out)} areas")
        self.data[level] = out
        return out

    def metrics(self, geo, add):
        t = self.table(geo.level)
        key = {"cbsa": geo.code, "county": county_key(geo), "us": "us"}[geo.level]
        rows = t.get(key)
        if not rows:
            return
        last = max(rows)
        v = rows[last]
        per = last[:7]
        thin = v.get("sold") is not None and v["sold"] < MIN_REDFIN_SALES and geo.level != "us"
        if thin:
            M.log(f"{geo.label}: Redfin: only {v['sold']:.0f} homes sold in {per}; price, days-on-market and sale-to-list "
                  f"figures left out (fewer than {MIN_REDFIN_SALES})")
        else:
            add("rf_price", v["price"], per, REDFIN_PAGE)
            add("rf_price_g1", v["price_yoy"], f"{per}, 12 months", REDFIN_PAGE)
            add("rf_sold_g1", v["sold_yoy"], f"{per}, 12 months", REDFIN_PAGE)
            add("rf_dom", v["dom"], per, REDFIN_PAGE)
            add("rf_sale_to_list", v["stl"], per, REDFIN_PAGE)
        add("rf_supply", v["supply"], per, REDFIN_PAGE)
        add("rf_inventory_g1", v["inv_yoy"], f"{per}, 12 months", REDFIN_PAGE)
        M.ts_add(geo, "median sale price (Redfin)", [(p, rows[p]["price"]) for p in sorted(rows)[-72:]], "Redfin Data Center")


# --------------------------------------------------------------------------- Apartment List

class AptList:
    """Apartment List posts its national CSVs behind a download menu; we read the file links off that page."""

    def __init__(self):
        self.links = None
        self.data = {}

    def find_links(self):
        if self.links is not None:
            return self.links
        self.links = {}
        status, body = M.http(APTLIST_PAGE)
        html = (body or b"").decode("utf-8", "replace").replace("\\u002F", "/").replace("\\/", "/")
        for u in re.findall(r"(?:https?:)?//[^\"'\s<>]+?\.csv", html):
            u = "https:" + u if u.startswith("//") else u
            name = u.rsplit("/", 1)[-1].lower()
            if re.match(r"apartment_list_rent_estimates_\d{4}_\d{2}\.csv$", name):  # not the _summary file
                self.links["rent"] = max(self.links.get("rent", ""), u, key=lambda x: x.rsplit("/", 1)[-1])
            elif re.match(r"apartment_list_vacancy_index_\d{4}_\d{2}\.csv$", name):
                self.links["vacancy"] = max(self.links.get("vacancy", ""), u, key=lambda x: x.rsplit("/", 1)[-1])
        if not self.links:
            # the page sometimes answers cloud servers (like GitHub's) without the links: use the last known ones
            known = M.HERE / "aptlist_links.json"
            if known.exists():
                self.links = json.loads(known.read_text())
            M.log(f"Apartment List: its data page (HTTP {status}, {len(body or b'')} bytes) listed no files; "
                  + (f"using the last known files: {', '.join(u.rsplit('/', 1)[-1] for u in self.links.values())}"
                     if self.links else "skipped"))
        return self.links

    def table(self, kind):
        if kind in self.data:
            return self.data[kind]
        out = {}
        url = self.find_links().get(kind)
        body = _download(url, f"aptlist_{kind}.csv") if url else None
        if body:
            r = csv.DictReader(_text(body))
            dates = [h for h in r.fieldnames if re.match(r"\d{4}_\d{2}$", h)]
            for row in r:
                if row.get("bed_size") and row["bed_size"].lower() not in ("overall", "all"):
                    continue
                lt = (row.get("location_type") or "").lower()
                fips = (row.get("location_fips_code") or row.get("fips_code") or "").strip()
                pts = [(d.replace("_", "-") + "-01", M.num(row[d])) for d in dates if M.num(row[d]) is not None]
                if kind == "vacancy":
                    pts = [(d, v * 100 if v < 1 else v) for d, v in pts]  # published as a share
                if lt == "national":
                    out["us"] = pts
                elif lt == "metro":
                    if fips:
                        out[("cbsa", fips.zfill(5))] = pts
                    out[("cbsa-name", metro_key(row.get("location_name") or row.get("metro") or ""))] = pts
                elif lt == "county":
                    if fips:
                        out[("county", fips.zfill(5))] = pts
                    nm, _, st = (row.get("location_name") or "").rpartition(",")
                    out[("county-name", (_norm(nm), st.strip().upper()))] = pts
            M.log(f"Apartment List {kind}: {len(out)} areas")
        self.data[kind] = out
        return out

    def metrics(self, geo, add):
        for kind, key in (("rent", "al_rent"), ("vacancy", "al_vacancy")):
            t = self.table(kind)
            if geo.level == "us":
                pts = t.get("us")
            elif geo.level == "cbsa":
                pts = t.get(("cbsa", geo.code)) or t.get(("cbsa-name", metro_key(geo.name)))
            else:
                pts = t.get(("county", geo.code)) or t.get(("county-name", county_key(geo)))
            if not pts:
                continue
            d, v = pts[-1]
            add(key, v, d[:7], APTLIST_PAGE)
            prior = dict(pts).get(f"{int(d[:4]) - 1}{d[4:]}")
            if prior is not None:
                if kind == "rent":
                    add("al_rent_g1", M.pct(v, prior), f"{d[:7]}, 12 months", APTLIST_PAGE)
                else:
                    add("al_vacancy_chg", v - prior, f"{d[:7]}, 12 months", APTLIST_PAGE)


# --------------------------------------------------------------------------- GSA federal leases

IOLP_PAGE = "https://catalog.data.gov/dataset/inventory-of-owned-and-leased-properties-iolp"
PLACE_SUFFIX = re.compile(r"\s+(city|town|village|borough|cdp|municipality|township|city and borough|"
                          r"unified government|consolidated government|metropolitan government|urban county)(\s*\(.*\))?$", re.I)


def _iso_date(x):
    """'7/26/2034', a datetime, or '2034-07-26' -> '2034-07-26' ('' if unreadable)."""
    if hasattr(x, "date"):
        return x.date().isoformat()
    t = str(x or "").strip()
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
    if m:
        return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return t[:10] if re.match(r"\d{4}-\d{2}-\d{2}", t) else ""


class FederalLeases:
    """GSA's weekly list of every federal lease. Rows give city and state, which we place in a county
    through the Census place-by-county files (the same files the town search uses)."""

    def __init__(self):
        self.by_county = None
        self.us = None
        self.url = None
        self.asof = ""

    def _lease_url(self):
        """The current weekly file's link, read off the data.gov dataset page (its name carries the date)."""
        status, body = M.http(IOLP_PAGE)
        html = (body or b"").decode("utf-8", "replace")
        links = sorted(set(re.findall(r"https://inventory\.data\.gov/[^\"'\s<>]+?iolp-leases\.xlsx", html)))
        if not links:
            M.log("GSA leases: no lease file link on the data.gov page (it may have changed); skipped")
            return None
        m = re.search(r"(\d{4}-\d{2}-\d{2})-iolp-leases", links[-1])
        self.asof = m.group(1) if m else ""
        return links[-1]

    def _city_counties(self):
        """('towson', 'MD') -> ['24005']"""
        out = {}
        for abbr, (fips, _) in M.STATES.items():
            url = f"https://www2.census.gov/geo/docs/reference/codes2020/place_by_cou/st{fips}_{abbr.lower()}_place_by_county2020.txt"
            body = M.cached(url, f"place_by_county_{fips}.txt", 3650)
            if not body:
                continue
            for r in csv.DictReader(io.StringIO(body.decode("latin-1")), delimiter="|"):
                name = PLACE_SUFFIX.sub("", r.get("PLACENAME", "")).strip()
                key = (_norm(name), abbr)
                c = fips + r["COUNTYFP"].zfill(3)
                if c not in out.setdefault(key, []):
                    out[key].append(c)
        return out

    def load(self):
        if self.by_county is not None:
            return
        self.by_county, self.us = {}, []
        self.url = self._lease_url()
        if not self.url:
            return
        body = M.cached(self.url, "gsa_iolp_leases.xlsx", 7)
        if not body:
            return
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(body), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = ws.iter_rows(values_only=True)
        hdr = [str(h or "").strip().lower() for h in next(rows)]

        def col(*words):
            return next((i for i, h in enumerate(hdr) if all(w in h for w in words)), None)
        ci, cs, csf, cexp = col("city"), col("state"), col("rentable"), col("expiration")
        if None in (ci, cs, csf):
            M.log(f"GSA leases: unexpected columns {hdr[:20]}; skipped")
            return
        places = self._city_counties()
        missed = 0
        for r in rows:
            city, st = str(r[ci] or "").strip(), str(r[cs] or "").strip().upper()[:2]
            sf = M.num(r[csf]) or 0
            exp = r[cexp] if cexp is not None else None
            exp = _iso_date(exp)
            rec = (sf, exp)
            self.us.append(rec)
            counties = places.get((_norm(PLACE_SUFFIX.sub("", city)), st))
            if not counties:
                missed += 1
                continue
            self.by_county.setdefault(counties[0], []).append(rec)  # a town split across counties counts in its first
        M.log(f"GSA leases ({self.asof or 'latest'}): {len(self.us)} leases, {missed} with a city we could not place in a county")

    def metrics(self, geo, add):
        self.load()
        if self.by_county is None or not self.us:
            return
        if geo.level == "us":
            recs = self.us
        elif geo.level == "county":
            recs = self.by_county.get(geo.code, [])
        else:
            recs = [x for c in (geo.counties or []) for x in self.by_county.get(c, [])]
        cutoff = (M.NOW + M.dt.timedelta(days=730)).date().isoformat()
        total = sum(sf for sf, _ in recs)
        soon = sum(sf for sf, e in recs if e and e <= cutoff)
        per = f"GSA list of {self.asof}" if self.asof else "latest GSA list"
        page = "https://www.iolp.gsa.gov/iolp/"
        add("fed_leases", len(recs), per, self.url or page)
        add("fed_lease_ksf", total / 1000, per, self.url or page)
        add("fed_lease_exp24_ksf", soon / 1000, f"{per}, expiring by {cutoff}", self.url or page)
        if total and len(recs) >= 5:  # a share of one or two leases is all-or-nothing, not a trend
            add("fed_lease_exp24_share", soon / total * 100, f"{per}, expiring by {cutoff}", self.url or page)


_SOURCES = None


def company_metrics(geo, add):
    """Run all three; each one fails on its own without stopping the others."""
    global _SOURCES
    if _SOURCES is None:
        on = enabled_set()
        _SOURCES = ([Zillow()] if "zillow" in on else []) + ([Redfin()] if "redfin" in on else []) + \
                   ([AptList()] if "apartmentlist" in on else []) + [FederalLeases()]
    for s in _SOURCES:
        try:
            s.metrics(geo, add)
        except Exception as e:
            M.log(f"{getattr(geo, 'label', geo.name)}: {type(s).__name__} failed: {e}")
