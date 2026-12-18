"""Commercial property records from state tax rolls: Maryland, New Jersey and Washington, DC.

Each publishes its whole assessment roll free on a public map server:
  * Maryland: SDAT's real property data on MD iMAP (use, building square feet, year built, full-cash value, last sale)
  * New Jersey: the MOD-IV tax list on NJGIN (property class, year built, last sale; no building size)
  * DC: the Office of Tax and Revenue's Integrated Tax System extract on DC GIS (use, assessed value, last sale)

This module pulls only commercial, industrial, apartment and hotel properties, sorts them into the property types a
CRE team uses, places each one in a county (and a town by its city or municipality), and summarises:
how much of each type exists, how old it is, how many sales closed in the latest 12 months and for how much, and
the price per square foot of recent office and industrial sales (Maryland only, the one roll with building size).
It also lists the largest recent sales.

Sales are each state's arm's-length (market) transfers only. A sale of several parcels at one price is counted once.
New Jersey assessments are not at market value (each town revalues on its own schedule), so no NJ value totals.
"""
import json
import re
import statistics
import time
import urllib.parse
from datetime import date, datetime, timezone

import market_pull as M
import market_sources as S

MD_URL = "https://mdgeodata.md.gov/imap/rest/services/PlanningCadastre/MD_PropertyData/MapServer/0/query"
NJ_URL = "https://services2.arcgis.com/XVOqAjTOJ5P6ngMu/ArcGIS/rest/services/Parcels_Composite_NJ_WM/FeatureServer/0"
DC_URL = "https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/Property_and_Land_WebMercator/FeatureServer/53"
PAGES = {"MD": "https://sdat.dat.maryland.gov/RealProperty/Pages/default.aspx",
         "NJ": "https://nj.gov/njgin/edata/parcels/",
         "DC": "https://opendata.dc.gov/datasets/DCGIS::integrated-tax-system-public-extract"}
SRC = "State tax rolls (MD SDAT, NJ MOD-IV, DC OTR)"
PAGE = "https://nj.gov/njgin/edata/parcels/"

MD_COUNTY = {"ALLE": "24001", "ANNE": "24003", "BACI": "24510", "BACO": "24005", "CALV": "24009", "CARO": "24011",
             "CARR": "24013", "CECI": "24015", "CHAR": "24017", "DORC": "24019", "FRED": "24021", "GARR": "24023",
             "HARF": "24025", "HOWA": "24027", "KENT": "24029", "MONT": "24031", "PRIN": "24033", "QUEE": "24035",
             "STMA": "24037", "SOME": "24039", "TALB": "24041", "WASH": "24043", "WICO": "24045", "WORC": "24047"}
NJ_COUNTY = {"ATLANTIC": "34001", "BERGEN": "34003", "BURLINGTON": "34005", "CAMDEN": "34007", "CAPE MAY": "34009",
             "CUMBERLAND": "34011", "ESSEX": "34013", "GLOUCESTER": "34015", "HUDSON": "34017", "HUNTERDON": "34019",
             "MERCER": "34021", "MIDDLESEX": "34023", "MONMOUTH": "34025", "MORRIS": "34027", "OCEAN": "34029",
             "PASSAIC": "34031", "SALEM": "34033", "SOMERSET": "34035", "SUSSEX": "34037", "UNION": "34039", "WARREN": "34041"}
NJ_TYPE = {"4A": "Commercial (office or retail)", "4B": "Industrial", "4C": "Apartments (5+ units)"}
DC_TYPE = {**{c: "Office" for c in ("005", "051", "052", "053", "056", "057", "058", "059")},
           **{c: "Retail" for c in ("004", "041", "042", "043", "044", "045", "046", "047", "048", "049", "061", "067", "068")},
           **{c: "Industrial" for c in ("007", "071", "072", "073", "074", "075", "076", "078", "079")},
           **{c: "Apartments (5+ units)" for c in ("021", "022", "025", "029")},
           **{c: "Hotel" for c in ("031", "032", "033")},
           "082": "Medical office", "088": "Medical office"}
MIN_SALE = 250_000  # smaller recorded prices are mostly partial interests, parking spaces and nominal transfers

METRICS = {
    "prop_n": ("Commercial, industrial, apartment and hotel properties on the tax roll", "count", SRC, PAGE),
    "prop_value": ("Assessed value of those properties (MD and DC; NJ assessments aren't at market value)", "$", SRC, PAGE),
    "prop_office_n": ("Office properties on the tax roll (MD and DC; NJ groups office with retail)", "count", SRC, PAGE),
    "prop_medical_n": ("Medical office properties on the tax roll (MD and DC)", "count", SRC, PAGE),
    "prop_office_sf": ("Office building space on the tax roll (MD)", "thousand sq ft", SRC, PAGE),
    "prop_retail_sf": ("Retail building space on the tax roll (MD)", "thousand sq ft", SRC, PAGE),
    "prop_ind_sf": ("Industrial and warehouse space on the tax roll (MD)", "thousand sq ft", SRC, PAGE),
    "prop_yr_med": ("Median year built, commercial and industrial buildings (MD and NJ)", "year", SRC, PAGE),
    "prop_sales_n": ("Commercial property sales, latest 12 months (market sales of $250k+)", "count", SRC, PAGE),
    "prop_sales_vol": ("Commercial property sales volume, latest 12 months", "$", SRC, PAGE),
    "prop_sales_g": ("Change in commercial sales volume vs the 12 months before", "%", SRC, PAGE),
    "prop_office_psf": ("Median office sale price per square foot, latest 24 months (MD)", "$/sf", SRC, PAGE),
    "prop_retail_psf": ("Median retail sale price per square foot, latest 24 months (MD)", "$/sf", SRC, PAGE),
    "prop_built_pre1980": ("Commercial and industrial buildings built before 1980 (MD and NJ)", "%", SRC, PAGE),
    "prop_built_2000": ("Commercial and industrial buildings built 2000 or later (MD and NJ)", "%", SRC, PAGE),
    "prop_ind_psf": ("Median industrial sale price per square foot, latest 24 months (MD)", "$/sf", SRC, PAGE),
}
BETTER = {"prop_sales_g": 1}
SECTION = ("Commercial property records (MD, NJ, DC tax rolls)", list(METRICS))
COMMERCIAL = {"Office", "Medical office", "Retail", "Industrial", "Commercial (office or retail)", "Hotel"}


def register():
    M.METRICS.update(METRICS)


def md_type(desc):
    d = (desc or "").upper()
    head = d.split(" ")[0]
    if head == "OFFICE":
        return "Medical office" if "MEDICAL" in d else "Office"
    if head in ("STORE", "RESTAURANT", "BANK"):
        return "Retail"
    if head in ("WAREHOUSE", "INDUSTRY"):
        return "Industrial"
    if head == "HOUSING" and "APARTMENT" in d:
        return "Apartments (5+ units)"
    if head == "TRAVEL" and ("HOTEL" in d or "MOTEL" in d):
        return "Hotel"
    return None


def _ymd(s):
    """A date from the formats the rolls use: YYYYMMDD, YYMMDD, MMDDYY, MM/DD/YYYY, ISO, or epoch milliseconds."""
    if s in (None, ""):
        return None
    if isinstance(s, (int, float)):
        try:
            return datetime.fromtimestamp(s / 1000, tz=timezone.utc).date()
        except (ValueError, OSError, OverflowError):
            return None
    t = str(s).strip()
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%m/%d/%Y", "%y%m%d", "%m%d%y"):
        try:
            d = datetime.strptime(t[:10] if "-" in t or "/" in t else t, fmt).date()
        except ValueError:
            continue
        if 1950 <= d.year <= date.today().year:
            return d
    return None


def _num(x):
    try:
        v = float(str(x).replace(",", "").replace("$", ""))
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def _short_type(t):
    return {"Commercial (office or retail)": "Commercial", "Apartments (5+ units)": "Apartments"}.get(t, t)


class Parcels:
    def __init__(self):
        self.recs = {}  # county fips -> [record]
        self.asof = {}  # state -> latest sale date seen
        self.loaded = []
        for st, fn in (("MD", self._md), ("NJ", self._nj), ("DC", self._dc)):
            try:
                n = fn()
                if n:
                    self.loaded.append(st)
            except Exception as e:  # noqa: BLE001  one state failing never stops the others
                M.log(f"Property records: {st} failed: {e}")
        self.by_city = {}
        for c, lst in self.recs.items():
            for r in lst:
                self.by_city.setdefault((r["st"], r["city"]), []).append(r)
        M.log(f"Property records: {sum(len(v) for v in self.recs.values())} properties in {len(self.recs)} counties "
              f"({', '.join(self.loaded) or 'none'}); latest sales {', '.join(f'{k} {v}' for k, v in self.asof.items())}")

    # ------------------------------------------------------------------ download
    def _query(self, url, where, fields, name, order="OBJECTID", page=2000):
        """Every row of an ArcGIS layer matching `where`, in pages, cached for a week (the rolls change monthly at most)."""
        p = M.CACHE / f"parcels_{name}.json"
        if p.exists() and time.time() - p.stat().st_mtime < 7 * 86400:
            return json.loads(p.read_text())
        rows, off = [], 0
        while True:
            q = urllib.parse.urlencode({"where": where, "outFields": fields, "returnGeometry": "false", "resultOffset": off,
                                        "resultRecordCount": page, "orderByFields": order, "f": "json"})
            status, body = M.http(url + "?" + q, tries=4, timeout=180)
            if status != 200 or not body:
                raise RuntimeError(f"HTTP {status} at row {off}")
            d = json.loads(body)
            if "error" in d:
                raise RuntimeError(str(d["error"])[:200])
            f = d.get("features") or []
            rows += [x["attributes"] for x in f]
            if not f or not (d.get("exceededTransferLimit") or len(f) >= page):
                break
            off += len(f)
        M.CACHE.mkdir(exist_ok=True)
        p.write_text(json.dumps(rows))
        return rows

    def _add(self, county, rec):
        if county:
            self.recs.setdefault(county, []).append(rec)
            if rec["sale"] and (rec["st"] not in self.asof or rec["sale"] > self.asof[rec["st"]]):
                self.asof[rec["st"]] = rec["sale"]

    def _md(self):
        rows = self._query(MD_URL, "CIUSE IS NOT NULL AND CIUSE<>''",
                           "ACCTID,JURSCODE,ADDRESS,CITY,CIUSE,DESCCIUSE,YEARBLT,SQFTSTRC,TRADATE,CONSIDR1,CONVEY1,NFMTTLVL",
                           "md", order="ACCTID")
        n = 0
        for r in rows:
            t = md_type(r.get("DESCCIUSE"))
            if not t:
                continue
            sale = _ymd(r.get("TRADATE"))
            price = _num(r.get("CONSIDR1"))
            ok = str(r.get("CONVEY1") or "").strip() in ("1", "3") and price and price >= MIN_SALE
            yr = _num(r.get("YEARBLT"))
            self._add(MD_COUNTY.get((r.get("JURSCODE") or "").strip()), {
                "st": "MD", "id": r.get("ACCTID"), "type": t, "addr": (r.get("ADDRESS") or "").strip().title(),
                "city": (r.get("CITY") or "").strip().lower(), "sf": _num(r.get("SQFTSTRC")) or None,
                "yr": int(yr) if yr and 1700 < yr <= date.today().year else None, "value": _num(r.get("NFMTTLVL")),
                "sale": sale.isoformat() if ok and sale else None, "price": price if ok and sale else None})
            n += 1
        M.log(f"Property records: Maryland {n} commercial, industrial, apartment and hotel parcels of {len(rows)} read")
        return n

    def _nj(self):
        rows = self._query(NJ_URL + "/query", "PROP_CLASS IN ('4A','4B','4C')",
                           "PAMS_PIN,PROP_CLASS,COUNTY,MUN_NAME,PROP_LOC,YR_CONSTR,DEED_DATE,SALE_PRICE,SALES_CODE", "nj")
        n, bad_dates = 0, 0
        for r in rows:
            t = NJ_TYPE.get((r.get("PROP_CLASS") or "").strip().upper())
            if not t:
                continue
            sale = _ymd(r.get("DEED_DATE"))
            if r.get("DEED_DATE") and not sale:
                bad_dates += 1
            price = _num(r.get("SALE_PRICE"))
            ok = str(r.get("SALES_CODE") or "").strip() in ("", "0", "00") and price and price >= MIN_SALE
            yr = _num(r.get("YR_CONSTR"))
            mun = re.sub(r"\s+(city|town|township|twp|borough|boro|village)$", "", (r.get("MUN_NAME") or "").strip(), flags=re.I)
            self._add(NJ_COUNTY.get((r.get("COUNTY") or "").strip().upper()), {
                "st": "NJ", "id": r.get("PAMS_PIN"), "type": t, "addr": (r.get("PROP_LOC") or "").strip().title(),
                "city": mun.lower(), "sf": None, "yr": int(yr) if yr and 1700 < yr <= date.today().year else None,
                "value": None, "sale": sale.isoformat() if ok and sale else None, "price": price if ok and sale else None})
            n += 1
        sample = [r.get("DEED_DATE") for r in rows[:5]]
        M.log(f"Property records: New Jersey {n} class 4A/4B/4C parcels; deed date sample {sample}, {bad_dates} unreadable")
        return n

    def _dc(self):
        codes = ",".join(f"'{c}'" for c in DC_TYPE)
        rows = self._query(DC_URL + "/query", f"USECODE IN ({codes})", "SSL,USECODE,PREMISEADD,ASSESSMENT,SALEPRICE,SALEDATE,SALETYPE", "dc")
        n = 0
        types = {}
        for r in rows:
            t = DC_TYPE.get((r.get("USECODE") or "").strip())
            if not t:
                continue
            st = (r.get("SALETYPE") or "").strip()
            types[st] = types.get(st, 0) + 1
            sale = _ymd(r.get("SALEDATE"))
            price = _num(r.get("SALEPRICE"))
            # DC labels sales "Improved" or "Vacant" (the lot), not market vs non-market: keep both, and rely on the
            # $250k floor to drop nominal transfers
            ok = price and price >= MIN_SALE
            self._add("11001", {
                "st": "DC", "id": r.get("SSL"), "type": t, "addr": (r.get("PREMISEADD") or "").strip().title(),
                "city": "washington", "sf": None, "yr": None, "value": _num(r.get("ASSESSMENT")),
                "sale": sale.isoformat() if ok and sale else None, "price": price if ok and sale else None})
            n += 1
        M.log(f"Property records: DC {n} commercial, apartment and hotel lots; sale types {sorted(types.items(), key=lambda x: -x[1])[:6]}")
        return n

    # ------------------------------------------------------------------ per location
    def metrics(self, g, add):
        if not self.recs:
            return None
        if g.level == "county":
            counties = [g.code]
        elif g.level == "cbsa":
            counties = list(getattr(g, "counties", []))
        else:
            return None
        have = [c for c in counties if c in self.recs]
        if not have:
            return None
        note = "" if len(have) == len(counties) else f"; covers {len(have)} of {len(counties)} counties (MD, NJ and DC only)"
        return self.summarise([r for c in have for r in self.recs[c]], add, note)

    def town(self, name, state_fips, add):
        st = M.FIPS_TO_ABBR.get(state_fips)
        nm = S.PLACE_SUFFIX.sub("", name.split(",")[0]).strip().lower()
        rs = self.by_city.get((st, nm))
        if not rs:
            return None
        how = "municipality" if st == "NJ" else "property address city"
        return self.summarise(rs, add, f"; matched by {how}")

    def summarise(self, rs, add, note=""):
        sts = sorted({r["st"] for r in rs})
        roll = f"{', '.join(sts)} tax roll{'s' if len(sts) > 1 else ''}, {M.NOW:%b %Y}{note}"
        add("prop_n", len(rs), roll, PAGES[sts[0]])
        vals = [r["value"] for r in rs if r["value"]]
        if vals and "NJ" not in sts:
            add("prop_value", sum(vals), roll, PAGES[sts[0]])
        for key, t in (("prop_office_n", "Office"), ("prop_medical_n", "Medical office")):
            if "NJ" not in sts:
                add(key, sum(1 for r in rs if r["type"] == t), roll, PAGES[sts[0]])
        if "MD" in sts:
            for key, types in (("prop_office_sf", ("Office", "Medical office")), ("prop_retail_sf", ("Retail",)),
                               ("prop_ind_sf", ("Industrial",))):
                add(key, sum(r["sf"] or 0 for r in rs if r["type"] in types and r["st"] == "MD") / 1000, roll + " (Maryland parcels)", PAGES["MD"])
        yrs = [r["yr"] for r in rs if r["yr"] and r["type"] in COMMERCIAL]
        if len(yrs) >= 10:
            add("prop_yr_med", statistics.median(yrs), roll + f" ({len(yrs):,} buildings)", PAGES[sts[0]])
            add("prop_built_pre1980", sum(1 for y in yrs if y < 1980) / len(yrs) * 100, roll + f" ({len(yrs):,} buildings)", PAGES[sts[0]])
            add("prop_built_2000", sum(1 for y in yrs if y >= 2000) / len(yrs) * 100, roll + f" ({len(yrs):,} buildings)", PAGES[sts[0]])
        # sales: one per (state, date, price) so a multi-parcel deal counts once; windows end at the roll's latest sale
        deals = {}
        for r in rs:
            if r["sale"]:
                k = (r["st"], r["sale"], r["price"])
                d = deals.setdefault(k, {"st": r["st"], "sale": r["sale"], "price": r["price"], "parcels": [], "sf": 0})
                d["parcels"].append(r)
                d["sf"] += r["sf"] or 0
                d["sf_all"] = d.get("sf_all", True) and bool(r["sf"])
        end = max(self.asof[s] for s in sts if s in self.asof) if any(s in self.asof for s in sts) else None
        if end:
            e = date.fromisoformat(end)
            y1 = date(e.year - 1, e.month, 1).isoformat()
            y2 = date(e.year - 2, e.month, 1).isoformat()
            last = [d for d in deals.values() if d["sale"] >= y1]
            prev = [d for d in deals.values() if y2 <= d["sale"] < y1]
            per = f"12 months to {e:%b %Y} (recorded market sales of $250k+{note})"
            add("prop_sales_n", len(last), per, PAGES[sts[0]])
            vol = sum(d["price"] for d in last)
            add("prop_sales_vol", vol, per, PAGES[sts[0]])
            pv = sum(d["price"] for d in prev)
            if pv and len(prev) >= 5 and len(last) >= 5:
                add("prop_sales_g", (vol / pv - 1) * 100, f"12 months to {e:%b %Y} vs the 12 months before{note}", PAGES[sts[0]])
            for key, types in (("prop_office_psf", ("Office", "Medical office")), ("prop_retail_psf", ("Retail",)),
                               ("prop_ind_psf", ("Industrial",))):
                ps = [d["price"] / d["sf"] for d in deals.values() if d["sale"] >= y2 and d["st"] == "MD" and d["sf"] >= 2000
                      and d.get("sf_all") and all(p["type"] in types for p in d["parcels"])]
                if len(ps) >= 5:
                    add(key, statistics.median(ps), f"24 months to {e:%b %Y}, {len(ps)} Maryland sales of 2,000+ sq ft{note}", PAGES["MD"])
            recent = sorted((d for d in deals.values() if d["sale"] >= y2), key=lambda d: -d["price"])[:15]
            out = []
            for d in recent:
                # the address: the first parcel in the sale that has one on the roll (lots and garages often have none)
                withaddr = [p for p in d["parcels"] if p["addr"]]
                p0 = withaddr[0] if withaddr else d["parcels"][0]
                extra = len(d["parcels"]) - 1
                addr = p0["addr"] or f"No street address on the tax roll (account {p0['id']})"
                types = sorted({_short_type(p["type"]) for p in d["parcels"]})
                yrs_d = [p["yr"] for p in d["parcels"] if p["yr"]]
                if d["st"] != "MD":
                    why = "Building size isn't on this state's tax roll"
                elif not d["sf"]:
                    why = "Building size isn't recorded on the tax roll for this property"
                elif not d.get("sf_all"):
                    why = "Size is recorded for only some of the parcels sold, so price per sq ft would be overstated"
                elif d["sf"] < 2000:
                    why = "Under 2,000 sq ft of building (land or small-building sale)"
                else:
                    why = ""
                out.append({"addr": addr + (f" (+{extra} parcel{'s' if extra > 1 else ''})" if extra else ""),
                            "city": p0["city"].title(), "st": d["st"], "type": " / ".join(types), "date": d["sale"],
                            "price": round(d["price"]), "sf": round(d["sf"]) if d["sf"] and d.get("sf_all") else None,
                            "psf": None if why else round(d["price"] / d["sf"]), "why": why or None,
                            "yr": min(yrs_d) if yrs_d else None, "url": PAGES[d["st"]], "acct": p0["id"]})
            # median price per square foot by property type and sale year (Maryland, the roll with building size)
            by = {}
            for d in deals.values():
                types = {p["type"] for p in d["parcels"]}
                if d["st"] != "MD" or d["sf"] < 2000 or not d.get("sf_all") or len(types) != 1:
                    continue
                t = _short_type(types.pop())
                by.setdefault(t, {}).setdefault(d["sale"][:4], []).append(d["price"] / d["sf"])
            first = str(e.year - 9)
            psf_years = {t: {y: [round(statistics.median(v)), len(v)] for y, v in sorted(ys.items()) if len(v) >= 3 and y >= first}
                         for t, ys in by.items()}
            psf_years = {t: v for t, v in psf_years.items() if v}
            return {"sales": out, "psf_years": psf_years, "through": e.isoformat(),
                    "through_by_state": {st: self.asof[st] for st in sts if st in self.asof}}
        return {"sales": [], "psf_years": {}}
