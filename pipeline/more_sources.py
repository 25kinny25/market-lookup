"""More free government sources for the national build, each pulled in bulk once and then answered from memory:

  Census Business Dynamics Statistics (BDS)  business openings and closings
  Census County Business Patterns (CBP)      establishment counts: professional services, finance, doctors' offices
  Census Quarterly Workforce Indicators (QWI) hiring and turnover, all private and office-using industries
  IRS SOI county-to-county migration          income of people moving in and out
  USAspending.gov                             federal contract dollars by place of performance
  FEMA National Risk Index                    natural hazard risk and expected annual building losses

Each loader logs and gives up quietly on failure, so one source never breaks the build. A metro is built from
its counties where the source has no metro level (IRS, USAspending, FEMA).
"""
import csv
import io
import json
import re
import zipfile

import market_pull as M

CENSUS = "https://api.census.gov/data"
METRO_FOR = "metropolitan statistical area/micropolitan statistical area:*"

METRICS = {
    "bds_entry_rate": ("Business openings: new establishments as % of all (BDS)", "%", "Census Business Dynamics Statistics",
                       "https://www.census.gov/programs-surveys/bds.html"),
    "bds_exit_rate": ("Business closings: establishments closed as % of all (BDS)", "%", "Census Business Dynamics Statistics",
                      "https://www.census.gov/programs-surveys/bds.html"),
    "bds_net_rate": ("Net business formation: openings minus closings (BDS)", "pts", "Census Business Dynamics Statistics",
                     "https://www.census.gov/programs-surveys/bds.html"),
    "cbp_office_estabs_g5": ("Office-using establishments (finance, professional services, information), 5-year change",
                             "%", "Census County Business Patterns", "https://www.census.gov/programs-surveys/cbp.html"),
    "cbp_estabs": ("Business establishments, all industries", "count", "Census County Business Patterns",
                   "https://www.census.gov/programs-surveys/cbp.html"),
    "cbp_estabs_g5": ("Business establishments, all industries, 5-year change", "%", "Census County Business Patterns",
                      "https://www.census.gov/programs-surveys/cbp.html"),
    "cbp_retail_estabs_g5": ("Retail establishments (NAICS 44-45), 5-year change", "%", "Census County Business Patterns",
                             "https://www.census.gov/programs-surveys/cbp.html"),
    "cbp_ind_estabs_g5": ("Industrial establishments (manufacturing, wholesale, transportation and warehousing), 5-year change",
                          "%", "Census County Business Patterns", "https://www.census.gov/programs-surveys/cbp.html"),
    "cbp_med_estabs": ("Doctors', dentists' and other health practitioners' offices", "count",
                       "Census County Business Patterns", "https://www.census.gov/programs-surveys/cbp.html"),
    "cbp_med_per10k": ("Health practitioners' offices per 10,000 residents", "per 10,000",
                       "Census County Business Patterns", "https://www.census.gov/programs-surveys/cbp.html"),
    "cbp_med_estabs_g5": ("Health practitioners' offices, 5-year change", "%", "Census County Business Patterns",
                          "https://www.census.gov/programs-surveys/cbp.html"),
    "qwi_hire_rate": ("Hiring rate: private hires over the last 4 quarters as % of jobs (QWI; churn, not growth: not scored)", "%",
                      "Census Quarterly Workforce Indicators", "https://www.census.gov/data/developers/data-sets/qwi.html"),
    "qwi_office_hire_rate": ("Office-using hiring rate (finance, professional services, information) (QWI)", "%",
                             "Census Quarterly Workforce Indicators", "https://www.census.gov/data/developers/data-sets/qwi.html"),
    "qwi_net_rate": ("Net job change at private employers, last 4 quarters, % of jobs (QWI: jobs added minus jobs cut)", "%",
                     "Census Quarterly Workforce Indicators", "https://www.census.gov/data/developers/data-sets/qwi.html"),
    "qwi_office_net_rate": ("Office-using net job change, last 4 quarters, % of jobs (QWI: jobs added minus jobs cut)", "%",
                            "Census Quarterly Workforce Indicators", "https://www.census.gov/data/developers/data-sets/qwi.html"),
    "qwi_turnover": ("Quarterly job turnover rate, private jobs (QWI)", "%", "Census Quarterly Workforce Indicators",
                     "https://www.census.gov/data/developers/data-sets/qwi.html"),
    "irs_net_agi": ("Net income moving in: income of households moving in minus moving out (IRS)", "$",
                    "IRS SOI county-to-county migration", "https://www.irs.gov/statistics/soi-tax-stats-migration-data"),
    "irs_in_agi": ("Average income of households moving in (IRS, per tax return)", "$", "IRS SOI county-to-county migration",
                   "https://www.irs.gov/statistics/soi-tax-stats-migration-data"),
    "irs_out_agi": ("Average income of households moving out (IRS, per tax return)", "$", "IRS SOI county-to-county migration",
                    "https://www.irs.gov/statistics/soi-tax-stats-migration-data"),
    "fed_contracts": ("Federal contract dollars performed here, last fiscal year", "$", "USAspending.gov",
                      "https://www.usaspending.gov/search"),
    "fed_contracts_pc": ("Federal contract dollars per resident, last fiscal year", "$", "USAspending.gov",
                         "https://www.usaspending.gov/search"),
    "fed_contracts_g5": ("Federal contract dollars, change vs 5 years earlier", "%", "USAspending.gov",
                         "https://www.usaspending.gov/search"),
    "nri_score": ("Natural hazard risk score (FEMA, 0-100, higher = riskier than more US counties)", "index",
                  "FEMA National Risk Index", "https://hazards.fema.gov/nri/"),
    "nri_eal_rate": ("Expected annual natural-hazard loss per $1M of building value (FEMA)", "$",
                     "FEMA National Risk Index", "https://hazards.fema.gov/nri/"),
}
RANGES = {"bds_entry_rate": (2, 25), "bds_exit_rate": (2, 25), "bds_net_rate": (-10, 10), "qwi_hire_rate": (10, 150),
          "qwi_office_hire_rate": (5, 150), "qwi_turnover": (2, 25), "qwi_net_rate": (-15, 15), "qwi_office_net_rate": (-25, 25), "cbp_med_per10k": (0, 60), "nri_score": (0, 100),
          "irs_in_agi": (10000, 600000), "irs_out_agi": (10000, 600000)}
BETTER = {"qwi_net_rate": 1, "qwi_office_net_rate": 1, "bds_entry_rate": 1, "bds_net_rate": 1, "bds_exit_rate": -1, "cbp_office_estabs_g5": 1, "cbp_med_estabs_g5": 1, "cbp_estabs_g5": 1, "cbp_retail_estabs_g5": 1, "cbp_ind_estabs_g5": 1,
          "irs_net_agi": 1, "fed_contracts_g5": 1, "nri_score": -1,
          "nri_eal_rate": -1}
SECTION_ADDS = {  # section name in national.SECTIONS -> metrics to append
    "Demand: people and households": ["irs_net_agi", "irs_in_agi", "irs_out_agi"],
    "Demand: jobs": ["qwi_net_rate", "qwi_office_net_rate", "qwi_hire_rate", "qwi_office_hire_rate", "qwi_turnover", "bds_entry_rate", "bds_exit_rate",
                     "bds_net_rate", "cbp_estabs", "cbp_estabs_g5", "cbp_office_estabs_g5", "cbp_retail_estabs_g5", "cbp_ind_estabs_g5", "cbp_med_estabs", "cbp_med_per10k", "cbp_med_estabs_g5"],
    "Risk": ["nri_score", "nri_eal_rate", "fed_contracts", "fed_contracts_pc", "fed_contracts_g5"],
}


def register():
    M.METRICS.update(METRICS)
    M.RANGES.update(RANGES)


def _key():
    k = M.KEYS.get("census") if isinstance(M.KEYS, dict) else None
    return f"&key={k}" if k else ""


def _census(path, params):
    q = "&".join(f"{a}={b}".replace(" ", "%20") for a, b in params)
    url = f"{CENSUS}/{path}?{q}{_key()}"
    try:
        status, body = M.http(url, timeout=300, tries=3)
    except RuntimeError:
        return None, url
    if status != 200 or not body:
        return None, url
    try:
        rows = json.loads(body)
    except ValueError:
        return None, url
    head = rows[0]
    return [dict(zip(head, r)) for r in rows[1:]], url


def _code(rec, level):
    if level == "county":
        return rec["state"].zfill(2) + rec["county"].zfill(3)
    if level == "cbsa":
        return rec[METRO_FOR.split(":")[0]]
    if level == "zip":
        return str(rec.get("zip code") or rec.get("zipcode") or "").zfill(5)
    return "00000"


FOR = {"county": [("for", "county:*"), ("in", "state:*")], "cbsa": [("for", METRO_FOR)], "us": [("for", "us:*")]}


# ------------------------------------------------------------------ BDS
class BDS:
    VARS = "ESTABS_ENTRY_RATE,ESTABS_EXIT_RATE"

    def __init__(self):
        self.year, self.data, self.url = None, {}, {}
        self.pred = "time"
        for y in range(M.THIS_YEAR - 1, M.THIS_YEAR - 5, -1):
            for pred in ("time", "YEAR"):
                rows, u = _census("timeseries/bds", [("get", self.VARS)] + FOR["us"] + [(pred, y), ("NAICS", "00")])
                if rows:
                    self.year, self.pred = y, pred
                    break
                M.log(f"BDS: {y} not available with {pred}= ({M.redact(u)})")
            if self.year:
                break
        if not self.year:
            M.log("BDS: no recent year answered; skipped")
            return
        for level in ("county", "cbsa", "us"):
            rows, u = _census("timeseries/bds", [("get", self.VARS)] + FOR[level] + [(self.pred, self.year), ("NAICS", "00")])
            self.url[level] = u
            self.data[level] = {_code(r, level): r for r in rows or []}
        M.log(f"BDS {self.year}: {len(self.data.get('cbsa', {}))} metro/micro areas, {len(self.data.get('county', {}))} counties")

    def metrics(self, g, add):
        r = self.data.get(g.level, {}).get(g.code)
        if not r:
            return
        en, ex = M.num(r.get("ESTABS_ENTRY_RATE")), M.num(r.get("ESTABS_EXIT_RATE"))
        per = f"{self.year} (March to March)"
        add("bds_entry_rate", en, per, self.url[g.level])
        add("bds_exit_rate", ex, per, self.url[g.level])
        if en is not None and ex is not None:
            add("bds_net_rate", en - ex, per, self.url[g.level])


# ------------------------------------------------------------------ CBP
class CBP:
    OFFICE = ("51", "52", "54")
    MED = ("6211", "6212", "6213")
    ALL = ("00",)
    RETAIL = ("44-45",)
    IND = ("31-33", "42", "48-49")
    GROUPS = (("cbp_office_estabs_g5", OFFICE), ("cbp_med_estabs_g5", MED), ("cbp_estabs_g5", ALL),
              ("cbp_retail_estabs_g5", RETAIL), ("cbp_ind_estabs_g5", IND))
    ZIP_SRC = ("Census ZIP Code Business Patterns (by USPS ZIP code)", "https://www.census.gov/programs-surveys/cbp.html")

    def __init__(self):
        self.year, self.data, self.url = None, {}, {}
        for y in range(M.THIS_YEAR - 1, M.THIS_YEAR - 5, -1):
            if self._pull(y, "us"):
                self.year = y
                break
        if not self.year:
            M.log("County Business Patterns: no recent year answered; skipped")
            return
        for y in (self.year, self.year - 5):
            for level in ("county", "cbsa", "us"):
                self._pull(y, level)
        M.log(f"County Business Patterns {self.year} vs {self.year - 5}: "
              f"{len(self.data.get((self.year, 'county'), {}))} counties")

    def load_zips(self):
        """ZIP Code Business Patterns for the same two years: one call per year, every ZIP. Establishment counts are
        never suppressed in CBP (only jobs and payroll are), so sums over industries are safe."""
        if not self.year:
            return False
        ok = all(self._pull(y, "zip") for y in (self.year, self.year - 5))
        M.log(f"ZIP Business Patterns {self.year} vs {self.year - 5}: "
              f"{len(self.data.get((self.year, 'zip'), {})):,} ZIPs" + ("" if ok else " (a year failed)"))
        return ok

    def _pull(self, year, level):
        codes = self.OFFICE + self.MED + self.ALL + self.RETAIL + self.IND
        for var in ("NAICS2022", "NAICS2017"):
            if level == "zip":  # 2018 and earlier sit in a separate "zbp" dataset with its own geography name
                path, fr = (f"{year}/zbp", [("for", "zipcode:*")]) if year <= 2018 else (f"{year}/cbp", [("for", "zip code:*")])
            else:
                path, fr = f"{year}/cbp", FOR[level][:1]
            params = [("get", f"ESTAB,{var}")] + fr + [(var, c) for c in codes]
            rows, u = _census(path, params)
            if rows:
                out = self.data.setdefault((year, level), {})
                for r in rows:
                    code = _code(r, level) if level != "county" else r["state"] + r["county"]
                    out.setdefault(code, {})[r[var]] = M.num(r.get("ESTAB"))
                self.url[(year, level)] = u
                return True
        return False

    def _get(self, year, g):
        if g.level == "cbsa" and getattr(g, "counties", None):  # CBP files each year's metro on that year's boundary
            rows = [self.data.get((year, "county"), {}).get(c) for c in g.counties]
            if not rows or any(r is None for r in rows):
                return None
            out = {}
            for code in self.OFFICE + self.MED + self.ALL + self.RETAIL + self.IND:
                vals = [r.get(code) for r in rows]
                out[code] = None if any(v is None for v in vals) else sum(vals)
            return out
        return self.data.get((year, "zip" if g.level == "zcta" else g.level), {}).get(g.code)

    def metrics(self, g, add, pop_k):
        now, old = self._get(self.year, g), self._get(self.year - 5, g)
        if not now:
            return
        lvl = {"cbsa": "county", "zcta": "zip"}.get(g.level, g.level)
        u = self.url.get((self.year, lvl), "")
        per = f"{self.year} (March)" + (", summed from the metro's counties" if g.level == "cbsa" else "")
        if g.level == "zcta":
            per = f"{self.year} (March), by USPS ZIP code"
            add = (lambda a: lambda k, v, p, url: a(k, v, p, url, src=self.ZIP_SRC))(add)

        def total(d, codes):
            vals = [d.get(c) for c in codes]
            return None if any(v is None for v in vals) else sum(vals)  # a suppressed industry makes the sum unreliable
        med = total(now, self.MED)
        add("cbp_estabs", total(now, self.ALL), per, u)
        add("cbp_med_estabs", med, per, u)
        if med is not None and pop_k:
            add("cbp_med_per10k", med / (pop_k * 1000) * 10000, per, u)
        if old:
            pu = u + " | " + self.url.get((self.year - 5, lvl), "")
            for key, codes in self.GROUPS:
                a, b = total(now, codes), total(old, codes)
                if a is not None and b:
                    add(key, (a / b - 1) * 100, f"{self.year - 5}-{self.year}", pu)


# ------------------------------------------------------------------ QWI
ALL_STATES = ["01", "02", "04", "05", "06", "08", "09", "10", "11", "12", "13", "15", "16", "17", "18", "19", "20", "21", "22",
              "23", "24", "25", "26", "27", "28", "29", "30", "31", "32", "33", "34", "35", "36", "37", "38", "39", "40", "41",
              "42", "44", "45", "46", "47", "48", "49", "50", "51", "53", "54", "55", "56"]


class QWI:
    """Hires and employment by state for the latest 4 quarters every state has published; metro areas are
    returned by state part and summed."""
    OFFICE = ("51", "52", "54")

    def __init__(self, states):
        self.data = {}  # (level, code, group) -> {"hires", "emp", "turn": [..]}
        self.period, self.url = None, "https://api.census.gov/data/timeseries/qwi/sa"
        latest = None
        for back in range(2, 10):  # QWI lags roughly 3 to 4 quarters; find the newest quarter for Maryland as a probe
            y, q = self._quarter(back)
            rows, _ = _census("timeseries/qwi/sa", [("get", "Emp")] + [("for", "state:24"), ("time", f"{y}-Q{q}")])
            if rows:
                latest = back + 1  # step back one more quarter so slower states are in too
                break
        if not latest:
            M.log("QWI: no recent quarter answered; skipped")
            return
        quarters = [self._quarter(latest + i) for i in range(4)]
        self.period = f"{quarters[-1][0]} Q{quarters[-1][1]} to {quarters[0][0]} Q{quarters[0][1]}"
        n = 0
        jobs = [(lvl, geo, st) for st in states for lvl, geo in (("county", "county:*"), ("cbsa", METRO_FOR))]
        jobs += [("us", f"state:{st}", None) for st in ALL_STATES]  # the US is the sum of every state
        for level, geo, st in jobs:
            for y, q in quarters:
                for group, inds in (("all", ("00",)), ("office", self.OFFICE)):
                    params = [("get", "HirA,Emp,TurnOvrS,FrmJbC,industry"), ("for", geo)] + ([("in", f"state:{st}")] if st else [])
                    params += [("time", f"{y}-Q{q}"), ("ownercode", "A05"), ("sex", "0"), ("agegrp", "A00")]
                    params += [("industry", i) for i in inds]
                    rows, _ = _census("timeseries/qwi/sa", params)
                    n += 1
                    for r in rows or []:
                        code = (r["state"] + r["county"]) if level == "county" else \
                            r[METRO_FOR.split(":")[0]] if level == "cbsa" else "00000"
                        d = self.data.setdefault((level, code, group), {"hires": 0.0, "emp": 0.0, "turn": [], "q": set(),
                                                                        "states": set(), "net": 0.0, "net_emp": 0.0, "net_q": set()})
                        d["states"].add(r.get("state"))
                        d["n_states"] = len(d["states"])
                        h, e = M.num(r.get("HirA")), M.num(r.get("Emp"))
                        if h is not None and e is not None:
                            d["hires"] += h
                            d["emp"] += e
                            d["q"].add((y, q))
                        c = M.num(r.get("FrmJbC"))
                        if c is not None and e:
                            d["net"] += c
                            d["net_emp"] += e
                            d["net_q"].add((y, q))
                        t = M.num(r.get("TurnOvrS"))
                        if t is not None and group == "all":
                            d["turn"].append((t, e or 0))
        M.log(f"QWI {self.period}: {n} requests, {sum(1 for k in self.data if k[0] == 'cbsa' and k[2] == 'all')} metro/micro areas")

    @staticmethod
    def _quarter(back):
        y, q = M.NOW.year, (M.NOW.month - 1) // 3 + 1
        for _ in range(back):
            q -= 1
            if q == 0:
                y, q = y - 1, 4
        return y, q

    def metrics(self, g, add):
        if not self.period:
            return
        level = g.level
        for group, key in (("all", "qwi_hire_rate"), ("office", "qwi_office_hire_rate")):
            d = self.data.get((level, g.code, group))
            if not d or len(d["q"]) < (1 if level == "us" else 4) or not d["emp"]:
                continue
            if level == "us" and d.get("n_states", 0) < 45:
                continue  # too many states missing for a fair US figure
            # annual hiring rate: hires / jobs per quarter, times 4 (robust if a state is a quarter behind)
            note = f" ({d['n_states']} of {len(ALL_STATES)} states)" if level == "us" and d["n_states"] < len(ALL_STATES) else ""
            add(key, d["hires"] / d["emp"] * 4 * 100, self.period + note, self.url)
            # net change: jobs added minus jobs cut at private employers over the 4 quarters, as % of average jobs
            if len(d["net_q"]) == len(d["q"]) and d["net_emp"]:
                add(key.replace("hire_rate", "net_rate"), d["net"] / (d["net_emp"] / len(d["net_q"])) * 100, self.period + note, self.url)
            if group == "all" and d["turn"]:
                w = sum(e for _, e in d["turn"])
                if w:
                    add("qwi_turnover", sum(t * e for t, e in d["turn"]) / w * 100 if max(t for t, _ in d["turn"]) < 1
                        else sum(t * e for t, e in d["turn"]) / w, self.period, self.url)


# ------------------------------------------------------------------ IRS migration
class IRS:
    BASE = "https://www.irs.gov/pub/irs-soi/"

    def __init__(self):
        self.inflow, self.outflow, self.pairs_in, self.pairs_out, self.years = {}, {}, {}, {}, None
        for yy in range(M.THIS_YEAR - 2000 - 1, M.THIS_YEAR - 2000 - 6, -1):
            tag = f"{yy - 1:02d}{yy:02d}"
            fin = M.cached(f"{self.BASE}countyinflow{tag}.csv", f"irs_countyinflow{tag}.csv", 120)
            fout = M.cached(f"{self.BASE}countyoutflow{tag}.csv", f"irs_countyoutflow{tag}.csv", 120)
            if fin and fout and fin[:20].lower().startswith(b"y2_statefips"):
                self.years = (2000 + yy - 1, 2000 + yy)
                self.url = f"{self.BASE}countyinflow{tag}.csv | {self.BASE}countyoutflow{tag}.csv"
                self._read(fin, "in")
                self._read(fout, "out")
                break
        if self.years:
            M.log(f"IRS migration {self.years[0]}-{self.years[1]}: {len(self.inflow)} counties")
        else:
            M.log("IRS migration: no recent county files found; skipped")

    def _read(self, body, way):
        for r in csv.DictReader(io.StringIO(body.decode("latin-1"))):
            try:
                y2 = r["y2_statefips"].zfill(2) + r["y2_countyfips"].zfill(3)
                y1 = r["y1_statefips"].zfill(2) + r["y1_countyfips"].zfill(3)
                n1, agi = int(r["n1"]), int(r["agi"])
            except (KeyError, ValueError):
                continue
            if way == "in":   # y2 = destination (this county), y1 = origin
                here, there = y2, y1
            else:             # y1 = origin (this county), y2 = destination
                here, there = y1, y2
            if there == "97000":  # total US (domestic) migration row
                (self.inflow if way == "in" else self.outflow)[here] = (n1, agi)
            elif int(there[:2]) <= 56 and there != here and n1 >= 0:
                (self.pairs_in if way == "in" else self.pairs_out)[(here, there)] = (n1, agi)

    def metrics(self, g, add):
        if not self.years:
            return
        counties = [g.code] if g.level == "county" else list(getattr(g, "counties", [])) if g.level == "cbsa" else []
        if not counties:
            return
        inside = set(counties)
        tot = {"in": [0, 0], "out": [0, 0]}
        for c in counties:
            for way, src, pairs in (("in", self.inflow, self.pairs_in), ("out", self.outflow, self.pairs_out)):
                v = src.get(c)
                if not v or v[0] < 0:
                    return  # a county with suppressed totals: skip rather than undercount
                tot[way][0] += v[0]
                tot[way][1] += v[1]
                if len(inside) > 1:  # moves between counties of the same metro aren't moves into the metro
                    for o in inside - {c}:
                        p = pairs.get((c, o))
                        if p:
                            tot[way][0] -= p[0]
                            tot[way][1] -= p[1]
        per = f"tax years {self.years[0]}-{self.years[1]}, domestic moves"
        (ni, ai), (no, ao) = tot["in"], tot["out"]
        add("irs_net_agi", (ai - ao) * 1000, per, self.url)  # agi is in thousands of dollars
        if ni:
            add("irs_in_agi", ai * 1000 / ni, per, self.url)
        if no:
            add("irs_out_agi", ao * 1000 / no, per, self.url)


# ------------------------------------------------------------------ USAspending
class Contracts:
    URL = "https://api.usaspending.gov/api/v2/search/spending_by_geography/"

    def __init__(self):
        fy = M.NOW.year if M.NOW.month >= 10 else M.NOW.year - 1  # last completed federal fiscal year (Oct-Sep)
        self.fy = fy
        self.now, self.old = self._pull(fy), self._pull(fy - 5)
        M.log(f"USAspending contracts FY{fy}: {len(self.now)} counties; FY{fy - 5}: {len(self.old)} counties")

    def _pull(self, fy):
        body = {"scope": "place_of_performance", "geo_layer": "county",
                "filters": {"award_type_codes": ["A", "B", "C", "D"],
                            "time_period": [{"start_date": f"{fy - 1}-10-01", "end_date": f"{fy}-09-30"}]}}
        try:
            status, raw = M.http(self.URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"},
                                 tries=3, timeout=300)
            res = json.loads(raw).get("results", []) if status == 200 else []
        except Exception as e:  # noqa: BLE001
            M.log(f"USAspending FY{fy}: {e}")
            return {}
        out = {}
        for r in res:
            code = re.sub(r"\D", "", str(r.get("shape_code", "")))
            if len(code) in (4, 5):
                out[code.zfill(5)] = (r.get("aggregated_amount"), r.get("population"))
        return out

    def metrics(self, g, add):
        counties = [g.code] if g.level == "county" else list(getattr(g, "counties", [])) if g.level == "cbsa" else \
            list(self.now) if g.level == "us" else []
        if not counties or not self.now:
            return
        amt = sum((self.now.get(c) or (0, 0))[0] or 0 for c in counties)
        pop = sum((self.now.get(c) or (0, 0))[1] or 0 for c in counties)
        per = f"FY{self.fy} (Oct {self.fy - 1} to Sep {self.fy}), contracts by place of performance"
        add("fed_contracts", amt, per, self.URL)
        if pop:
            add("fed_contracts_pc", amt / pop, per, self.URL)
        old = sum((self.old.get(c) or (0, 0))[0] or 0 for c in counties)
        if old > 0 and amt > 0:
            add("fed_contracts_g5", (amt / old - 1) * 100, f"FY{self.fy - 5} to FY{self.fy}, not inflation-adjusted", self.URL)


# ------------------------------------------------------------------ FEMA NRI
class NRI:
    PAGE = "https://hazards.fema.gov/nri/data-resources"
    FALLBACK = "https://hazards.fema.gov/nri/Content/StaticDocuments/DataDownload//NRI_Table_Counties/NRI_Table_Counties.zip"

    def __init__(self):
        self.rows, self.url = {}, self.FALLBACK
        try:
            status, page = M.http(self.PAGE, tries=2)
            m = re.search(rb'href="([^"]*NRI_Table_Counties[^"/]*\.zip)"', page or b"") if status == 200 else None
            if m:
                link = m.group(1).decode()
                self.url = link if link.startswith("http") else "https://hazards.fema.gov" + ("" if link.startswith("/") else "/nri/") + link
        except RuntimeError:
            pass
        body = None
        for url in dict.fromkeys([self.url, self.FALLBACK, self.FALLBACK.replace("//NRI_", "/NRI_")]):
            try:
                body = M.cached(url, "nri_counties.zip", 60)
            except RuntimeError as e:
                M.log(f"FEMA NRI: {e}")
            if body:
                self.url = url
                break
        if not body:
            local = M.CACHE.parent / "NRI_Table_Counties.zip"  # a copy uploaded to the repo by hand (FEMA blocks robots)
            if local.exists():
                body = local.read_bytes()
                self.url = "https://hazards.fema.gov/nri/data-resources"
                M.log(f"FEMA NRI: using the copy uploaded to the repo ({local.name}); re-upload when FEMA releases a new version")
        if not body:
            M.log("FEMA NRI: could not download the county table; skipped")
            return
        try:
            z = zipfile.ZipFile(io.BytesIO(body))
            name = next(n for n in z.namelist() if n.lower().endswith(".csv") and "counties" in n.lower())
            for r in csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig", "replace"))):
                code = (r.get("STCOFIPS") or "").zfill(5)
                if code.strip("0"):
                    self.rows[code] = r
        except Exception as e:  # noqa: BLE001
            M.log(f"FEMA NRI: could not read the county table ({e})")
        M.log(f"FEMA NRI: {len(self.rows)} counties")

    def metrics(self, g, add):
        if not self.rows:
            return
        counties = [g.code] if g.level == "county" else list(getattr(g, "counties", [])) if g.level == "cbsa" else \
            list(self.rows) if g.level == "us" else []
        rs = [self.rows[c] for c in counties if c in self.rows]
        if not rs:
            return
        if g.level == "county":
            r = rs[0]
            add("nri_score", M.num(r.get("RISK_SCORE")), f"National Risk Index, rating: {r.get('RISK_RATNG') or 'n/a'}", self.url)
        eal = [M.num(r.get("EAL_VALB")) for r in rs]
        bv = [M.num(r.get("BUILDVALUE")) for r in rs]
        if all(v is not None for v in eal + bv) and sum(bv):
            add("nri_eal_rate", sum(eal) / sum(bv) * 1e6, "National Risk Index, expected annual building loss", self.url)


# ------------------------------------------------------------------ entry points for national.py
def loaders(states):
    """Build every loader; each one is independent and a failure only removes its own metrics."""
    out = {}
    for name, make in (("BDS", BDS), ("CBP", CBP), ("QWI", lambda: QWI(states)), ("IRS", IRS),
                       ("USAspending", Contracts), ("FEMA", NRI)):
        try:
            out[name] = make()
        except Exception as e:  # noqa: BLE001
            M.log(f"{name}: failed to load ({e})")
    return out


HAS_DATA = {"BDS": lambda o: bool(o.year), "CBP": lambda o: bool(o.year), "QWI": lambda o: bool(o.period),
            "IRS": lambda o: bool(o.years), "USAspending": lambda o: bool(o.now), "FEMA": lambda o: bool(o.rows)}
PREFIX = {"BDS": "bds_", "CBP": "cbp_", "QWI": "qwi_", "IRS": "irs_", "USAspending": "fed_contracts", "FEMA": "nri_"}


def unavailable(loaded):
    """Metrics whose source loaded nothing this run: left off the site rather than shown as failures everywhere."""
    out = []
    for name, prefix in PREFIX.items():
        obj = loaded.get(name)
        if obj is None or not HAS_DATA[name](obj):
            out += [k for k in METRICS if k.startswith(prefix)]
    return out


def metrics(loaded, g, add, pop_k):
    for name, obj in loaded.items():
        try:
            if name == "CBP":
                obj.metrics(g, add, pop_k)
            else:
                obj.metrics(g, add)
        except Exception as e:  # noqa: BLE001
            M.log(f"{getattr(g, 'label', g.name)}: {name} failed: {e}")
