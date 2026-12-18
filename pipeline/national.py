"""
National build for the market lookup site.

Pulls every metro and micro area, every county and the US from the same free sources as
market_pull.py, but fetches each source in bulk (a handful of requests per source instead of
one per place), then writes the static data the website reads:

    site/data/search.json             every metro, county and town (place), for the search box
    site/data/loc/<id>.json           one file per metro, county and the US: every metric with
                                      its value, period, source and link, plus short histories
    site/data/meta.json               metric definitions, build time, notes

The website only ever asks two questions: "find places matching this text" and "give me this
location". Here the answers are files built ahead of time. A live server (option B) answers the
same two questions with the same JSON, built on demand by market_pull.py's per-place functions
through location_json() below, so the page does not change.

    python national.py                 full national build (takes a while the first time)
    python national.py --only 12580 24003 24510   a few areas, for testing

Keys come from config.ini or environment variables (CENSUS_API_KEY, BLS_API_KEY, FRED_API_KEY,
HUD_API_TOKEN, BEA_API_KEY), exactly as in market_pull.py.
"""

import argparse
import csv
import datetime as dt
import io
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import market_pull as M  # noqa: E402  (shared helpers, metric definitions and per-source maths)
import market_sources as S  # noqa: E402  (Zillow, Redfin, Apartment List)
import more_sources as X  # noqa: E402  (BDS, CBP, QWI, IRS, USAspending, FEMA)
import cmbs as C  # noqa: E402  (securitized commercial loans from SEC EDGAR)
import parcels as PR  # noqa: E402  (MD, NJ and DC tax rolls)
import crime as CR  # noqa: E402
import zips as Z  # noqa: E402  (ZIP pages and the "not a Census town" name lookup)

SITE = HERE.parent / "site"
DATA = SITE / "data"

SECTIONS = [  # how the website groups the metrics: demand, supply, pricing, risk
    ("Demand: people and households", ["pop_k", "pop_g1", "pop_g5", "pop_g5_acs", "pop_g10", "net_mig_per1k", "intl_mig_per1k",
                                       "households_k", "hh_g5", "median_age", "college_share", "age65_share", "age65_g5", "ba_share", "ba_share_chg"]),
    ("Demand: jobs", ["jobs_k", "job_g1", "job_g1_annual", "job_g5", "job_g10", "office_jobs_k", "office_jobs_share", "office_jobs_g1", "office_jobs_g5",
                      "office_jobs_g10", "health_jobs_g1", "health_jobs_g5", "health_jobs_g10", "retail_jobs_g5",
                      "industrial_jobs_g5", "leisure_jobs_g5", "estabs_g5", "lfpr", "wfh_share", "gdp_cagr5"]),
    ("Demand: income", ["med_hhi", "inc_g5_real", "pcpi", "pcpi_g5", "pcpi_g5_real", "pcpi_g10", "avg_pay", "avg_pay_g5_real"]),
    ("Supply: housing construction", ["permits_units", "permits_g1", "permits_g5", "permits_per1k", "permits_per_new_hh",
                                      "permits_mf_share"]),
    ("Pricing: rents", ["zori", "zori_g1", "zori_cagr5", "al_rent", "al_rent_g1", "fmr_1br", "fmr_2br", "fmr_g1", "fmr_cagr5",
                        "median_rent", "rent_g5_real", "rent_to_income", "renter_share", "rental_vacancy", "al_vacancy",
                        "al_vacancy_chg"]),
    ("Pricing: home values and sales", ["zhvi", "zhvi_g1", "zhvi_cagr5", "zhvi_g10", "hpi_g1", "hpi_cagr5", "hpi_g10",
                                        "rf_price", "rf_price_g1", "rf_sold_g1", "rf_dom", "rf_supply", "rf_sale_to_list",
                                        "rf_inventory_g1", "list_price", "list_price_g1", "inventory_g1", "home_value"]),
    ("Cost of living", ["rpp_all", "rpp_housing"]),
    ("Risk", ["unemp", "unemp_chg", "top_lq", "fed_jobs_share", "fed_lq", "job_g1_prior", "job_accel", "pop_accel",
              "crime_violent_rate", "crime_violent_g5", "crime_property_rate", "crime_property_g5"]),
    ("Federal government leases (GSA)", ["fed_leases", "fed_lease_ksf", "fed_lease_exp24_ksf", "fed_lease_exp24_share"]),
    ("Rates and inflation (US)", ["mortgage30", "mortgage30_chg", "treasury10", "cpi_g1"]),
]

LENSES = {  # property type -> the key numbers to lead with (most important first), and the sections to show first
    "Office": {"key": ["office_jobs_g5", "office_jobs_k", "qwi_office_net_rate", "cbp_office_estabs_g5", "fed_contracts_pc", "wfh_share",
                       "office_jobs_g1", "office_jobs_share", "job_g1", "job_g1_annual", "unemp", "fed_jobs_share",
                       "fed_lease_ksf", "fed_lease_exp24_share", "ba_share", "top_lq"],
               "sections": ["Demand: jobs", "Risk", "Federal government leases (GSA)", "Demand: income"]},
    "Medical office": {"key": ["age65_share", "age65_g5", "health_jobs_g5", "cbp_med_per10k", "cbp_med_estabs_g5", "health_jobs_g1",
                               "pop_g5", "net_mig_per1k", "med_hhi", "pcpi_g5_real", "hh_g5"],
                       "sections": ["Demand: people and households", "Demand: jobs", "Demand: income"]},
    "Retail": {"key": ["pop_g5", "inc_g5_real", "retail_jobs_g5", "hh_g5", "med_hhi", "pcpi_g5_real", "households_k",
                       "net_mig_per1k", "irs_in_agi", "irs_net_agi", "job_g1", "job_g1_annual", "unemp", "rpp_all"],
               "sections": ["Demand: people and households", "Demand: income", "Demand: jobs"]},
    "Industrial": {"key": ["industrial_jobs_g5", "pop_g5", "lfpr", "job_g1", "job_g1_annual", "unemp", "gdp_cagr5", "estabs_g5",
                           "avg_pay", "net_mig_per1k", "bds_net_rate", "nri_eal_rate"],
                   "sections": ["Demand: jobs", "Demand: people and households", "Risk"]},
    "Multifamily": {"key": ["zori_g1", "al_rent_g1", "al_vacancy", "rental_vacancy", "permits_per_new_hh", "renter_share",
                            "zori", "hh_g5", "rent_to_income", "permits_units", "permits_mf_share", "job_g1", "job_g1_annual", "med_hhi"],
                    "sections": ["Pricing: rents", "Supply: housing construction", "Demand: people and households"]},
}

BLIND_SPOTS = [  # what free data can't tell you, and where to get it. {county}, {metro}, {place} and {records} are filled
    # in by the website with the places on the page (generic wording when no place is open)
    {"item": "Office, industrial and retail vacancy, availability and asking rents",
     "where": "Broker quarterly market reports for {metro} (free PDFs from CBRE, JLL, Cushman & Wakefield, Colliers, Newmark "
              "and local brokerages), or a paid service such as CoStar"},
    {"item": "Leasing activity, net absorption and lease comps (rents paid, concessions, terms)",
     "where": "Broker quarterly reports for absorption; lease comps from CoStar or CompStak, or local brokers"},
    {"item": "Cap rates and investment sale comps",
     "where": "CBRE Cap Rate Survey (free, semiannual), broker investment reports, MSCI Real Capital Analytics or CoStar"},
    {"item": "Commercial construction pipeline (office, industrial, retail under construction or proposed)",
     "where": "Broker reports, {county} planning and permit records (usually on the county or city website), "
              "Dodge Construction Network or CoStar"},
    {"item": "Building-level data: ownership, assessed value, sale history and deeds",
     "where": "{records}"},
    {"item": "Tenant names, lease expirations and occupancy by building",
     "where": "CoStar or Reonomy, building owners and local brokers. GSA's federal leases are the only free tenant list "
              "and are included above"},
    {"item": "Office use and return-to-office (badge swipes, foot traffic)",
     "where": "{kastle}"},
    {"item": "Business-address vacancy by census tract (the closest free proxy for commercial vacancy)",
     "where": "HUD-USPS vacancy data (requires HUD USER registration; available only to government agencies and "
              "nonprofits) or broker vacancy reports"},
    {"item": "Loan performance and distress: occupancy, NOI, DSCR and watchlists on securitized loans",
     "where": "Securitized (CMBS) loans are included above from SEC EDGAR. Bank, life-company and agency loans aren't "
              "public; Trepp and MSCI cover more (paid), including servicer watchlists"},
    {"item": "Submarket differences inside {county} or {metro} (for example one office park vs another)",
     "where": "Broker submarket reports; the ZIP and town pages here help for residential demand"},
]


def step_of(source):
    """Which build step produces a metric, from its source name (matches the step names in main)."""
    for key, step in (("Population Estimates", "population"), ("ACS", "ACS"), ("QCEW", "QCEW"), ("Current Employment", "BLS"),
                      ("Unemployment", "BLS"), ("Consumer Price", "BLS"), ("Building Permits", "permits"), ("HUD", "HUD"),
                      ("BEA Regional (", "BEA"), ("GDP by county", "BEA"), ("via FRED", "FRED"), ("Zillow", "Zillow"),
                      ("Redfin", "Redfin"), ("Apartment List", "Apartment List"), ("GSA", "GSA"), ("FBI Crime", "FBI"),
                      ("Business Dynamics", "BDS"), ("County Business Patterns", "CBP"), ("ZIP Code Business Patterns", "CBP"), ("Workforce Indicators", "QWI"),
                      ("IRS SOI", "IRS"), ("USAspending", "USAspending"), ("FEMA", "FEMA"), ("SEC EDGAR", "CMBS"), ("State tax rolls", "property records")):
        if key in source:
            return step
    return ""


# +1: higher is better for a landlord/investor's demand case; -1: lower is better; 0: depends (prices, rents, sizes)
BETTER = {k: 1 for k in ("pop_g1", "pop_g5", "pop_g5_acs", "pop_g10", "pop_cagr5", "pop_accel", "net_mig_per1k", "intl_mig_per1k", "hh_g5",
                         "ba_share", "ba_share_chg", "job_g1", "job_g1_annual", "job_g5", "age65_g5", "job_g10", "job_cagr", "job_accel", "job_g1_prior",
                         "office_jobs_g1", "office_jobs_g5", "office_jobs_g10", "health_jobs_g1", "health_jobs_g5",
                         "health_jobs_g10", "retail_jobs_g5", "industrial_jobs_g5", "leisure_jobs_g5", "estabs_g5", "lfpr",
                         "gdp_cagr5", "med_hhi", "inc_g5_real", "pcpi", "pcpi_g5", "pcpi_g5_real", "pcpi_g10", "avg_pay",
                         "avg_pay_g5_real")}
BETTER.update({k: -1 for k in ("unemp", "unemp_chg", "rent_to_income", "fed_lease_exp24_share",
                               "rental_vacancy", "al_vacancy", "al_vacancy_chg")})
# rent growth is an owner's revenue growth; price levels, sizes, supply and concentration (location quotients) are context
BETTER.update({k: 1 for k in ("zori_g1", "zori_cagr5", "al_rent_g1", "rent_g5_real", "fmr_g1", "fmr_cagr5")})
# Only metrics with a direction are ranked, and rank 1 is always the best (see the ranking step in main)


def loc_id(geo):
    return "us" if geo.level == "us" else f"{geo.level}-{geo.code}"


# --------------------------------------------------------------------------- shared output shape

def location_json(geo, records, ts_rows, parents=None):
    """The JSON the website reads for one location. A live server returns exactly this."""
    metrics = {}
    for r in records:
        if r["value"] is None:
            continue
        metrics[r["metric"]] = {"value": r["value"], "period": r["period"], "source": r["source"],
                                "page": r["source_page"], "request": r["request"]}
    series = {}
    for t in ts_rows:
        series.setdefault(t["series"], []).append([t["date"], t["value"]])
    return {
        "id": loc_id(geo), "name": geo.label, "level": geo.level, "code": geo.code,
        "states": [M.FIPS_TO_ABBR.get(s, s) for s in geo.states],
        "parents": parents or [], "counties": [f"county-{c}" for c in getattr(geo, "counties", [])],
        "metrics": metrics, "series": series, "built": M.NOW.strftime("%Y-%m-%d %H:%M"),
    }


# --------------------------------------------------------------------------- universe

def build_universe(pop, only=None):
    geos, county_to_cbsa = [], {}
    for r in pop.cbsa_list():
        lsad = r["LSAD"]
        name = r["NAME"]
        sts = name.partition(",")[2].strip().split("-")
        g = M.Geo(name, "cbsa", r["CBSA"], [M.STATES[s][0] for s in sts if s in M.STATES])
        g.label = name + (" metro area" if lsad.startswith("Metro") else " micro area")
        g.micro = lsad.startswith("Micro")
        g.counties = pop.counties_of(r["CBSA"])
        for c in g.counties:
            county_to_cbsa[c] = r["CBSA"]
        geos.append(g)
    for r in pop.county_rows:
        if r.get("SUMLEV") != "050":
            continue
        code = r["STATE"].zfill(2) + r["COUNTY"].zfill(3)
        st = M.FIPS_TO_ABBR.get(code[:2])
        if not st:
            continue
        g = M.Geo(f"{r['CTYNAME']}, {st}", "county", code, [code[:2]])
        g.label = g.name
        g.cbsa = county_to_cbsa.get(code)
        geos.append(g)
    if only:
        keep = set(only)
        geos = [g for g in geos if g.code in keep or (g.level == "county" and g.cbsa in keep)]
    us = M.Geo("United States", "us", "00000", [])
    us.label = "United States"
    return geos + [us], county_to_cbsa


def place_county_pop(multi):
    """{(place GEOID, county GEOID): 2020 Census residents} for towns that cross a county line.
    multi: {state fips: [5-digit place codes]}. The API takes a list of places (not a wildcard), so ask in batches."""
    out = {}
    for fips, codes in sorted(multi.items()):
        codes = sorted(set(codes))
        for i in range(0, len(codes), 40):
            chunk = codes[i:i + 40]
            u = (f"https://api.census.gov/data/2020/dec/pl?get=P1_001N&for=county%20(or%20part):*&in=state:{fips}%20place:{','.join(chunk)}"
                 + (f"&key={M.KEYS['census']}" if M.KEYS.get("census") else ""))
            try:
                body = M.cached(u, f"pl2020_place_county_{fips}_{i // 40}_{len(chunk)}_{chunk[0]}.json", 3650)
            except Exception as e:  # noqa: BLE001
                M.log(f"Places: 2020 Census place-county counts failed for state {fips}: {M.redact(str(e))[:120]}")
                body = None
            if not body:
                continue
            try:
                rows = json.loads(body)
            except ValueError:
                continue
            h = rows[0]
            for r in rows[1:]:
                d = dict(zip(h, r))
                out[(fips + d["place"], fips + d["county (or part)"])] = int(d["P1_001N"] or 0)
    M.log(f"Places: 2020 Census counts for {len(out)} place-county parts (used to pick each town's main county)")
    return out


def places_index(county_to_cbsa, cbsa_names, county_names):
    """Every town and census-designated place, with the counties and metro it sits in."""
    out = {}
    for abbr, (fips, _) in M.STATES.items():
        url = f"https://www2.census.gov/geo/docs/reference/codes2020/place_by_cou/st{fips}_{abbr.lower()}_place_by_county2020.txt"
        body = M.cached(url, f"place_by_county_{fips}.txt", 3650)
        if not body:
            M.log(f"Places: could not load {url}")
            continue
        rows = list(csv.DictReader(io.StringIO(body.decode("latin-1")), delimiter="|"))
        for r in rows:
            pf = r.get("PLACEFP")
            if not pf:
                continue
            key = fips + pf
            county = fips + r["COUNTYFP"].zfill(3)
            kind = "CDP" if r.get("PLACENAME", "").endswith(" CDP") else ""
            clean = S.PLACE_SUFFIX.sub("", r["PLACENAME"]).strip() or r["PLACENAME"]
            p = out.setdefault(key, {"name": f"{clean}, {abbr}", "counties": [], "cdp": kind})
            if county not in p["counties"]:
                p["counties"].append(county)
    # a town in several counties takes the county (and that county's metro) holding most of its residents
    # (2020 Census counts by place-county part); the others are listed only as a note, never used for figures
    multi = {}
    for key, p in out.items():
        if len(p["counties"]) > 1:
            multi.setdefault(key[:2], []).append(key[2:])
    share = place_county_pop(multi)
    items, seen = [], {}
    for key, p in sorted(out.items(), key=lambda kv: kv[1]["cdp"]):  # incorporated places before CDPs of the same name
        if len(p["counties"]) > 1:
            pops = {c: share.get((key, c), 0) for c in p["counties"]}
            tot = sum(pops.values())
            p["counties"].sort(key=lambda c: -pops[c])
            if tot:
                p["other_counties"] = [(c, round(pops[c] / tot * 100)) for c in p["counties"][1:]]
            p["counties"] = p["counties"][:1]
        cbsas = [county_to_cbsa[c] for c in p["counties"] if c in county_to_cbsa]
        go = [f"county-{c}" for c in p["counties"] if c in county_names] + [f"cbsa-{c}" for c in cbsas]
        name = p["name"]
        if name in seen and p["counties"]:  # two places with one name in a state: say which county
            name = f"{name} ({county_names.get(p['counties'][0], '').split(',')[0]})"
        seen[name] = True
        item = {"id": f"place-{key}", "name": name, "type": "place", "go": go}
        if p.get("other_counties"):
            item["also"] = [f"{county_names.get(c, c)} ({pc}% of residents)" if pc >= 1 else f"{county_names.get(c, c)} (under 1% of residents)"
                            for c, pc in p["other_counties"]]
        items.append(item)
    return items


# --------------------------------------------------------------------------- bulk fetchers (they replace market_pull's per-place calls)

class BulkACS(M.ACS):
    """ACS for every metro and county in a few requests per year; answers M.ACS.metrics() from memory."""

    FOR = {"cbsa": "metropolitan statistical area/micropolitan statistical area:*", "county": "county:*", "us": "us:1",
           "place": "place:*", "zcta": "zip code tabulation area:*"}

    def __init__(self):
        super().__init__()
        self.store = {}  # (year, survey, level) -> {code: rec}
        self.edu_store = {}

    def bulk(self, year, survey, level, variables):
        q = {"for": self.FOR[level]}
        if level == "place" or (level == "zcta" and year <= 2019):  # ZIPs sat inside states in the API until 2019
            q["in"] = "state:*"
        u = self.url(year, survey, q, variables)
        status, body = M.http(u, timeout=300)
        if status != 200 or not body:
            return None, u
        rows = json.loads(body)
        head = rows[0]
        out = {}
        for r in rows[1:]:
            rec = dict(zip(head, r))
            if level == "cbsa":
                code = rec[head[-1]]
            elif level == "county":
                code = rec["state"] + rec["county"]
            elif level == "place":
                code = rec["state"] + rec["place"]
            elif level == "zcta":
                code = rec["zip code tabulation area"]
            else:
                code = "00000"
            out[code] = rec
        return out, u

    def load(self, year, survey, level):
        key = (year, survey, level)
        if key in self.store:
            return self.store[key]
        core, u = self.bulk(year, survey, level, self.CORE)
        if core is None:
            self.store[key] = ({}, u)
            return self.store[key]
        extra, _ = self.bulk(year, survey, level, self.EXTRA)
        if extra is None:
            extra = {}
            for v in self.EXTRA:
                one, _ = self.bulk(year, survey, level, [v])
                if one is None:
                    M.log(f"ACS {year} {survey}: variable {v} not available")
                    continue
                for code, rec in one.items():
                    extra.setdefault(code, {})[v] = rec.get(v)
        for code, rec in core.items():
            rec.update({k: v for k, v in (extra.get(code) or {}).items() if k in self.EXTRA})
        self.store[key] = (core, u)
        M.log(f"ACS {year} {survey} {level}: {len(core)} areas")
        return self.store[key]

    def same_area(self, geo, base):
        """The base-year metro covers today's counties if its population matches their July population estimate
        for that year (ACS is controlled to those estimates, so a real match is within about 1%)."""
        p0 = self.clean(base.get("B01003_001E"))
        pop = getattr(self, "pop", None)
        if not p0 or not pop or not getattr(geo, "counties", None):
            return True
        p_now, _ = pop.pop_10yr_ago(geo, self.base + 10)  # today's counties, in the base year
        if not p_now:
            return True
        return abs(p_now / p0 - 1) <= 0.02

    def get(self, geo, year):
        # towns: the 5-year survey only, so every town (and its change over time) uses the same survey
        for survey in (("acs5",) if geo.level in ("place", "zcta") else (self.force,) if getattr(self, "force", None) else ("acs1", "acs5")):
            data, u = self.load(year, survey, geo.level)
            rec = data.get(geo.code)
            if rec and (self.clean(rec.get("B19013_001E")) or 0) > 0:
                rec = dict(rec)
                gaps = [v for v in self.VARS if self.clean(rec.get(v)) is None]
                if gaps and survey == "acs1":
                    for y5 in (year, year - 1):
                        d5, _ = self.load(y5, "acs5", geo.level)
                        r5 = d5.get(geo.code) or {}
                        for v in list(gaps):
                            if self.clean(r5.get(v)) is not None:
                                rec[v] = r5[v]
                                gaps.remove(v)
                        if not gaps:
                            break
                for k in list(rec):
                    if k in self.VARS:
                        rec[k] = self.clean(rec[k])
                return rec, survey, self.page_url(year, survey, geo)
        return None, None, None

    def page_url(self, year, survey, geo):
        return self.url(year, survey, self.geo_q(geo), self.CORE + self.EXTRA)

    def education(self, geo, year, prefer=None):
        order = sorted(self.EDU, key=lambda e: e[0] != prefer)
        for label, nums_, den, sub in order:
            for survey in (("acs5",) if geo.level in ("place", "zcta") else (self.force,) if getattr(self, "force", None) else ("acs1", "acs5")):
                key = (year, survey, geo.level, label)
                vars_ = nums_ + ([den] if den else [])
                if key not in self.edu_store:
                    d, u = self.bulk(year, survey + sub, geo.level, vars_)
                    self.edu_store[key] = (d or {}, u)
                d, u = self.edu_store[key]
                rec = d.get(geo.code)
                if not rec:
                    continue
                vals = [self.clean(rec.get(v)) for v in nums_]
                if None in vals:
                    continue
                if den:
                    dv = self.clean(rec.get(den))
                    if not dv:
                        continue
                    return sum(vals) / dv * 100, f"{label}, {survey}", self.url(year, survey + sub, self.geo_q(geo), vars_)
                return vals[0], f"{label}, {survey}", self.url(year, survey + sub, self.geo_q(geo), vars_)
        return None, None, None


# QCEW: one file per industry holds every area, so ~25 industries x 3 years replace thousands of area files
QCEW_CODES = ["10", "1011", "1012", "1013", "1021", "1022", "1023", "1024", "1025", "1026", "1027", "31-33", "42", "44-45", "48-49",
              "51", "52", "53", "54", "55", "56", "62", "621", "622", "71", "72"]
_qcew = {}  # year -> {area: [rows]}
QCEW_KEEP = ("own_code", "industry_code", "annual_avg_emplvl", "avg_annual_pay", "annual_avg_estabs", "disclosure_code")


def qcew_load_year(year):
    if year in _qcew:
        return _qcew[year]
    by_area = {}
    got = 0
    for code in QCEW_CODES:
        url = f"https://data.bls.gov/cew/data/api/{year}/a/industry/{code.replace('-', '_')}.csv"  # 31-33 is 31_33 in file names
        body = M.cached(url, f"qcew_ind_{year}_{code}.csv", 90 if year >= M.THIS_YEAR - 2 else 3650)
        if not body:
            continue
        got += 1
        for r in csv.DictReader(io.StringIO(body.decode("utf-8", "replace"))):
            if r.get("own_code") not in ("0", "1", "5"):
                continue
            by_area.setdefault(r["area_fips"], []).append({k: r.get(k) for k in QCEW_KEEP})
    _qcew[year] = by_area
    M.log(f"QCEW {year}: {got} of {len(QCEW_CODES)} industry files, {len(by_area)} areas")
    return by_area


def county_detail_share(by_area):
    """Share of counties in a QCEW year that have private-industry detail."""
    cs = [rows for a, rows in by_area.items() if a[:1].isdigit() and not a.endswith("000")]
    return sum(1 for rows in cs if any(r.get("own_code") == "5" for r in rows)) / len(cs) if cs else 0


def bulk_qcew_year(area, year):
    rows = qcew_load_year(year).get(area)
    return (rows or None), f"https://data.bls.gov/cew/data/api/{year}/a/area/{area}.csv"


# FRED: GeoFRED returns one series family for every metro or county at one date
_fred_bulk = {}


def _rows_with_codes(obj):
    """Every dict with a 'code' and a 'value' anywhere inside a GeoFRED payload."""
    if isinstance(obj, dict):
        if "code" in obj and "value" in obj:
            yield obj
        else:
            for v in obj.values():
                yield from _rows_with_codes(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _rows_with_codes(v)


FREQ = {"annual": "a", "quarterly": "q", "monthly": "m", "semiannual": "sa", "weekly": "w", "daily": "d"}  # GeoFRED wants codes


def geofred_family(example_id, region_type, dates):
    """{code: {date: value}} for the family that example_id belongs to, at the given dates."""
    key = (example_id, region_type, tuple(dates))
    if key in _fred_bulk:
        return _fred_bulk[key]
    out = {}
    base = "https://api.stlouisfed.org/geofred"
    q = {"series_id": example_id, "api_key": M.KEYS["fred"], "file_type": "json"}
    status, body = M.http(f"{base}/series/group?" + urllib.parse.urlencode(q))
    try:
        g = json.loads(body)["series_group"]
        g = g[0] if isinstance(g, list) else g
    except Exception:
        M.log(f"GeoFRED: no series group for {example_id}")
        _fred_bulk[key] = out
        return out
    for d in dates:
        p = {"api_key": M.KEYS["fred"], "series_group": g["series_group"], "region_type": region_type,
             "date": d, "season": g.get("season", "NSA"), "units": g.get("units", ""),
             "frequency": FREQ.get(str(g.get("frequency", "")).lower(), g.get("frequency", "")), "file_type": "json"}
        status, body = M.http(f"{base}/regional/data?" + urllib.parse.urlencode(p), timeout=180)
        try:
            payload = json.loads(body)
        except Exception:
            payload = None
        got = 0
        for r in _rows_with_codes(payload or {}):  # {"meta": {..., "data": {date: [rows]}}}, parsed defensively
            v = M.num(r.get("value"))
            if v is not None:
                out.setdefault(str(r.get("code")).zfill(5), {})[d] = v
                got += 1
        if not got:
            M.log(f"GeoFRED {example_id} {d}: HTTP {status}, no rows; group {g}; answer starts {(body or b'')[:300]!r}")
    M.log(f"GeoFRED {example_id.rstrip('0123456789QA')} {region_type}: {len(out)} areas")
    _fred_bulk[key] = out
    return out


def months_back(d, n):
    y, m = int(d[:4]), int(d[5:7])
    t = y * 12 + m - 1 - n
    return f"{t // 12:04d}-{t % 12 + 1:02d}-01"


FRED_FAMILIES = {  # prefix -> (example series for a metro, for a county)
    "ATNHPIUS": ("ATNHPIUS12580Q", "ATNHPIUS24005A"),
    "MEDLISPRI": ("MEDLISPRI12580", "MEDLISPRI24005"),
    "ACTLISCOU": ("ACTLISCOU12580", "ACTLISCOU24005"),
    "RPPSERVERENT": ("RPPSERVERENT12580", None),
    "RPPALL": ("RPPALL12580", None),
}


def bulk_fred_obs_factory(per_series):
    def fred_obs(sid, start="2014-01-01"):
        m = re.match(r"^([A-Z]+?)(\d{5})([QA]?)$", sid)
        if m and m.group(1) in ("QGMP", "REALGDPALL"):
            return None, f"https://fred.stlouisfed.org/series/{sid}"  # GDP comes from BEA in bulk instead
        if not m or m.group(1) not in FRED_FAMILIES:
            return per_series(sid, start)  # US series: one request each
        prefix, code, suffix = m.groups()
        level = "county" if CURRENT.get("level") == "county" else "msa"
        example = FRED_FAMILIES[prefix][0 if level == "msa" else 1]
        if not example:
            return None, f"https://fred.stlouisfed.org/series/{sid}"
        if example not in LATEST:
            pts, _ = per_series(example, f"{M.THIS_YEAR - 3}-01-01")
            LATEST[example] = pts[-1][0] if pts else None
        last = LATEST[example]
        if not last:
            return None, f"https://fred.stlouisfed.org/series/{sid}"
        dates = [months_back(last, 120), months_back(last, 60), months_back(last, 12), last]
        fam = geofred_family(example, level, dates)
        if not fam:  # GeoFRED unavailable for this family: one request per series instead (slower, same data)
            return per_series(sid, start)
        vals = fam.get(code)
        if not vals:
            return None, f"https://fred.stlouisfed.org/series/{sid}"
        return sorted((d, v) for d, v in vals.items()), f"https://fred.stlouisfed.org/series/{sid}"
    return fred_obs


LATEST = {}
CURRENT = {}


# HUD: one request per state per year returns every metro and county rent area in that state
_hud = {}  # year or None -> {"metro": {cbsa: rec}, "county": {fips5: rec}}


def hud_year(year):
    if year in _hud:
        return _hud[year]
    out = {"metro": {}, "county": {}, "year": None}
    for abbr in M.STATES:
        time.sleep(0.7)  # HUD answers 429 (too many requests) if asked for 50 states at once
        try:
            d, _ = M.hud_get(f"statedata/{abbr}" + (f"?year={year}" if year else ""))
        except Exception as e:
            M.log(f"HUD {abbr} {year or 'latest'}: {e}")
            continue
        if not d:
            continue
        data = d.get("data", d)
        out["year"] = out["year"] or M.num(data.get("year"))
        for r in data.get("metroareas", []) or []:
            mm = re.match(r"METRO(\d{5})M(\d{5})", r.get("code", ""))
            if mm:
                out["metro"][mm.group(1)] = r
            else:
                mm = re.match(r"METRO(\d{5})", r.get("code", ""))
                if mm:
                    out["metro"].setdefault(mm.group(1), r)  # split metro: first HUD area listed
        for r in data.get("counties", []) or []:
            f = str(r.get("fips_code", ""))[:5]
            if f:
                out["county"][f] = r
    M.log(f"HUD FY{int(out['year']) if out['year'] else '?'}: {len(out['metro'])} metro areas, {len(out['county'])} counties")
    _hud[year] = out
    return out


def bulk_hud_metrics(geo, add):
    if not M.KEYS.get("hud") or geo.level == "us":
        return
    now = hud_year(None)
    yr = int(now["year"]) if now["year"] else None
    kind = "metro" if geo.level == "cbsa" else "county"
    r = now[kind].get(geo.code)
    if not r:
        return
    url = "https://www.huduser.gov/portal/datasets/fmr.html"
    two, one = M.num(r.get("Two-Bedroom")), M.num(r.get("One-Bedroom"))
    add("fmr_2br", two, f"FY{yr}", url)
    add("fmr_1br", one, f"FY{yr}", url)
    hist = [(yr, two)]
    if yr:
        for back in (1, 5):
            old = hud_year(yr - back)[kind].get(geo.code)
            o2 = M.num(old.get("Two-Bedroom")) if old else None
            hist.append((yr - back, o2))
            if back == 1:
                add("fmr_g1", M.pct(two, o2), f"FY{yr - 1} to FY{yr}", url)
            else:
                add("fmr_cagr5", M.cagr(two, o2, 5), f"FY{yr - 5} to FY{yr}", url)
    M.ts_add(geo, "HUD Fair Market Rent, 2-bedroom", sorted(hist), "HUD")


# BEA: one request per table line for all counties (and one for all metros)
_bea = {}


SINGLE_BEA = M.bea_values


def bulk_bea_values(table, line, geofips, years):
    """Same answer as market_pull.bea_values, served from one all-counties or all-metros request."""
    codes = geofips.split(",")
    if codes == ["00000"]:
        kind = "US"
    elif len(codes) == 1 and CURRENT.get("level") == "cbsa":
        kind = "MSA"
    else:
        kind = "COUNTY"
    key = (table, line, kind)
    if key not in _bea:
        _bea[key] = SINGLE_BEA(table, line, "00000" if kind == "US" else kind, years)
    vals, url, err = _bea[key]
    return {c: vals[c] for c in codes if vals and c in vals}, url, err




# --------------------------------------------------------------------------- build


# --------------------------------------------------------------------------- towns

TOWN_MIN_POP = 5000  # below this the 5-year survey's margins of error get too wide to be useful
SUBEST = "https://www2.census.gov/programs-surveys/popest/datasets/2020-{v}/cities/totals/sub-est{v}.csv"


class CityZillow:
    """Zillow's city-level home value and rent files, keyed by (city, state)."""

    FILES = {"zhvi": "zhvi/City_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv", "zori": "zori/City_zori_uc_sfrcondomfr_sm_month.csv"}

    def __init__(self):
        self.t = {}
        for kind, f in self.FILES.items():
            url = f"{S.ZILLOW}/{f}"
            body = M.cached(url, "zillow_" + f.split("/")[1], 7)
            out = {}
            if body:
                r = csv.reader(io.StringIO(body.decode("utf-8", "replace")))
                hdr = next(r)
                col = {h: i for i, h in enumerate(hdr)}
                dates = [(i, h) for i, h in enumerate(hdr) if re.match(r"\d{4}-\d{2}-\d{2}$", h)]
                for row in r:
                    key = (row[col["RegionName"]].strip().lower(), row[col["State"]].strip().upper())
                    pts = [(h, M.num(row[i])) for i, h in dates if i < len(row) and M.num(row[i]) is not None]
                    if key in out:
                        out[key] = None  # two cities with one name in a state: don't guess
                    else:
                        out[key] = pts
            self.t[kind] = (out, url)
            M.log(f"Zillow {kind.upper()} cities: {sum(1 for v in out.values() if v)} cities")

    def metrics(self, name, st, add, geo=None):
        for kind, (out, url) in self.t.items():
            pts = out.get((name.lower(), st))
            if pts:
                S._series_metrics(add, pts, kind, S.ZILLOW_PAGE)
                if geo is not None:  # monthly history for the trend line on the card
                    M.ts_add(geo, f"{kind} (Zillow)", pts[-72:], "Zillow Research")


ACS_SRC = ("Census American Community Survey 5-year", "https://www.census.gov/programs-surveys/acs")


REGION = {}  # state -> Census region
for _r, _sts in (("Northeast", "CT ME MA NH RI VT NJ NY PA"), ("Midwest", "IL IN MI OH WI IA KS MN MO NE ND SD"),
                 ("South", "DE DC FL GA MD NC SC VA WV AL KY MS TN AR LA OK TX"),
                 ("West", "AZ CO ID MT NV NM UT WY AK CA HI OR WA")):
    for _s in _sts.split():
        REGION[_s] = _r


def write_screens():
    """One small file per state for the statewide screener: every county, metro and town in the state with the
    figures the property-type lenses use. A town takes its county's figure where it has none, and says so."""
    sizes = {"pop_k", "jobs_k", "households_k", "office_jobs_k", "prop_office_sf"}  # never borrowed: a town's size is its own
    keys = sorted({k for L in LENSES.values() for k in L["key"]} | sizes | {"college_share", "fed_jobs_share", "pop_g5_acs",
                                                                         "med_hhi", "cmbs_n"})
    docs = {}
    for f in (DATA / "loc").glob("*.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("level") in ("county", "cbsa", "place"):
            docs[d["id"]] = d
    out = {}
    for d in docs.values():
        m = {k: round(d["metrics"][k]["value"], 3) for k in keys
             if isinstance(d["metrics"].get(k, {}).get("value"), (int, float))}
        borrowed = []
        if d["level"] == "place":
            cty = next((docs[c] for c in (d.get("counties") or []) + d.get("parents", []) if c.startswith("county-") and c in docs), None)
            if cty:
                for k in keys:
                    v = cty["metrics"].get(k, {}).get("value")
                    if k not in m and k not in sizes and isinstance(v, (int, float)):
                        m[k] = round(v, 3)
                        borrowed.append(k)
        row = {"id": d["id"], "n": d["name"], "l": d["level"], "m": m,
               "go": [d["id"]] + [p for p in d.get("parents", []) if p != "us"][:2]}
        if borrowed:
            row["b"] = borrowed
        if d.get("suppressed"):
            row["x"] = sorted(d["suppressed"])
        cached = sorted(k for k in keys if d["metrics"].get(k, {}).get("status") == "cached")
        if cached:
            row["c"] = cached
        if d["level"] == "cbsa" and d.get("peer") == "micro":
            row["l"] = "micro"
        for st in (d.get("states") or [])[: (None if d["level"] == "cbsa" else 1)]:
            out.setdefault(st, []).append(row)
    folder = DATA / "screen"
    folder.mkdir(exist_ok=True)
    for st, rows in out.items():
        (folder / f"{st}.json").write_text(json.dumps({"state": st, "rows": rows}, separators=(",", ":")), encoding="utf-8")
    (folder / "index.json").write_text(json.dumps({st: len(r) for st, r in sorted(out.items())}), encoding="utf-8")
    M.log(f"Screener: {len(out)} states, {sum(len(r) for r in out.values())} rows")



DIVISION = {}  # state -> Census division
for _d, _sts in (("New England", "CT ME MA NH RI VT"), ("Middle Atlantic", "NJ NY PA"), ("East North Central", "IL IN MI OH WI"),
                 ("West North Central", "IA KS MN MO NE ND SD"), ("South Atlantic", "DE DC FL GA MD NC SC VA WV"),
                 ("East South Central", "AL KY MS TN"), ("West South Central", "AR LA OK TX"),
                 ("Mountain", "AZ CO ID MT NV NM UT WY"), ("Pacific", "AK CA HI OR WA")):
    for _s in _sts.split():
        DIVISION[_s] = _d


def add_peers(rank_pool, peers):
    """Three similar places for each page: the same kind of place (metro, micro area, county, town), similar size
    (population within 2x, then closest on a log scale) and similar office-using share of jobs, taken from the same
    state first, then the same Census division, then anywhere. Each pick carries the reason (doc["peer_why"])."""
    import math
    pop = {lid: v for (peer, k), vals in rank_pool.items() if k == "pop_k" for v, lid in vals}
    office = {lid: v for (peer, k), vals in rank_pool.items() if k == "office_jobs_share" for v, lid in vals}
    groups = {}
    for lid, peer in peers.items():
        if peer in ("metro", "micro", "county", "place") and pop.get(lid):
            groups.setdefault(peer, []).append(lid)
    state = {}
    for lid in pop:
        f = DATA / "loc" / f"{lid}.json"
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            m = re.search(r", ([A-Z]{2})", d.get("name", ""))
            state[lid] = m.group(1) if m else ((d.get("states") or [""])[0])
    word = {"metro": "metro", "micro": "micro area", "county": "county", "place": "town"}
    fmt_pop = lambda v: f"{v / 1000:.2f}M" if v >= 1000 else f"{v:.0f}K" if v >= 10 else f"{v * 1000:,.0f}"
    n = 0
    for peer, ids in groups.items():
        by_state, by_div = {}, {}
        for x in ids:
            by_state.setdefault(state.get(x, ""), []).append(x)
            by_div.setdefault(DIVISION.get(state.get(x, ""), ""), []).append(x)
        ids.sort(key=lambda x: pop[x])
        pos = {x: i for i, x in enumerate(ids)}
        for lid in ids:
            p0, o0, st = pop[lid], office.get(lid), state.get(lid, "")

            def score(x):
                sc = abs(math.log(pop[x] / p0))
                if o0 is not None and office.get(x) is not None:
                    sc += abs(office[x] - o0) / 20
                return sc
            best, why = [], {}
            i = pos[lid]
            tiers = (("same state", by_state.get(st, [])), ("same region (" + DIVISION.get(st, "") + ")", by_div.get(DIVISION.get(st, ""), [])),
                     ("elsewhere in the US", ids[max(0, i - 200): i + 201]))
            for tier, pool in tiers:
                if len(best) >= 3:
                    break
                cands = [x for x in pool if x != lid and x not in best and 0.5 <= pop[x] / p0 <= 2]
                for x in sorted(cands, key=score)[:3 - len(best)]:
                    best.append(x)
                    bits = [f"{tier}", f"similar size ({fmt_pop(pop[x])} vs {fmt_pop(p0)} people)"]
                    if o0 is not None and office.get(x) is not None:
                        bits.append(f"office-using jobs {office[x]:.0f}% vs {o0:.0f}% of private jobs")
                    why[x] = f"Same kind of place ({word[peer]}); " + "; ".join(bits)
            f = DATA / "loc" / f"{lid}.json"
            doc = json.loads(f.read_text(encoding="utf-8"))
            doc["peers"], doc["peer_why"] = best, why
            f.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
            n += 1
    M.log(f"Peers: similar places found for {n} pages (same kind of place within 2x the population, similar office-job "
          f"share; same state first, then same Census division, then the US)")


def acs5_pass(acs, g, cpi):
    """The same Census figures from the 5-year survey, kept beside the 1-year ones. Towns only have the 5-year
    survey, so when a town sits next to its county, metro or the US the site shows every column from the 5-year
    survey instead of mixing the two."""
    if g.level == "place":
        return None
    saved = {k: getattr(g, k) for k in ("acs_pop", "hh_added") if hasattr(g, k)}
    out = {}

    def add5(metric, value, period, url):
        if value is not None and metric in M.METRICS:
            out[metric] = {"value": round(value, 3), "period": period}
    acs.force = "acs5"
    try:
        acs.metrics(g, add5, cpi)
    finally:
        acs.force = None
        for k, v in saved.items():
            setattr(g, k, v)
    return out or None


def build_towns(acs, cpi, cm, pr, places, built_ids, rank_pool, peers, pop_vintage):
    """A page for every town or census-designated place with at least TOWN_MIN_POP people (ACS 5-year), with its
    own Census figures, population estimates (incorporated towns), Zillow values and rents, and CMBS loans; the
    county and metro it sits in supply what isn't published for towns (jobs, unemployment, wages)."""
    yr = None
    for y in (acs.latest, acs.latest - 1):
        data, _ = acs.load(y, "acs5", "place")
        if data:
            yr = y
            break
    if not yr:
        M.log("Towns: no ACS 5-year place data; town pages skipped")
        return {}
    try:  # the 5-year survey five years earlier, for growth in places without yearly estimates
        old = acs.load(yr - 5, "acs5", "place")[0] or {}
    except Exception as e:  # noqa: BLE001
        old = {}
        M.log(f"Towns: ACS {yr - 5} place data failed: {e}")
    big = {code for code, rec in data.items() if (acs.clean(rec.get("B01003_001E")) or 0) >= TOWN_MIN_POP}
    # population estimates for incorporated places
    est, est_url = {}, None
    for v in (pop_vintage, pop_vintage - 1):
        if not v:
            continue
        est_url = SUBEST.format(v=v)
        body = M.cached(est_url, f"sub-est{v}.csv", 180)
        if body:
            for r in csv.DictReader(io.StringIO(body.decode("latin-1"))):
                if r.get("SUMLEV") in ("162", "170") and r.get("PLACE") not in (None, "", "00000", "99990"):
                    est[r["STATE"].zfill(2) + r["PLACE"].zfill(5)] = (v, r)
            break
    zc = CityZillow()
    done = {}
    t0 = time.time()
    for p in places:
        code = p["id"].split("-", 1)[1]
        counties = [x for x in p["go"] if x.startswith("county-") and x in built_ids]
        cbsas = [x for x in p["go"] if x.startswith("cbsa-") and x in built_ids]
        if code not in big or not (counties or cbsas):
            continue
        name = p["name"]
        st_abbr = name.rsplit(", ", 1)[-1][:2]
        g = M.Geo(name, "place", code, [code[:2]])
        g.label = name
        records, M.TS[:] = [], []

        def add(metric, value, period, url, g=g, src=None):
            if metric not in M.METRICS:
                return
            label, unit, source, page = M.METRICS[metric]
            if src:
                source, page = src
            records.append({"location": g.label, "typed_as": g.label, "geo_level": "place", "geo_code": g.code,
                            "metric": metric, "label": label, "value": None if value is None else round(value, 3),
                            "unit": unit, "period": period, "source": source, "source_page": page,
                            "request": M.redact(url or ""), "retrieved": M.NOW.strftime("%Y-%m-%d %H:%M")})
        try:
            acs.metrics(g, add, cpi)
        except Exception as e:  # noqa: BLE001
            M.log(f"{name}: ACS failed: {e}")
        rec = data.get(code) or {}
        if code in est:
            v, r = est[code]
            p_now, p1, p5 = (M.num(r.get(f"POPESTIMATE{y}")) for y in (v, v - 1, v - 5))
            add("pop_k", p_now / 1000 if p_now else None, f"July 1, {v} (Vintage {v})", est_url)
            if p_now and p1:
                add("pop_g1", M.pct(p_now, p1), f"{v - 1}-{v}", est_url)
            if p_now and p5:
                add("pop_g5", M.pct(p_now, p5), f"{v - 5}-{v}", est_url)
            M.ts_add(g, "Population", [(y, M.num(r.get(f"POPESTIMATE{y}"))) for y in range(2020, v + 1)],
                     "Census Population Estimates")
        else:  # census-designated places (e.g. Towson) get no yearly estimate: use the 5-year survey
            pa = acs.clean(rec.get("B01003_001E"))
            add("pop_k", pa / 1000 if pa else None, f"{yr - 4}-{yr} ACS 5-year (no yearly estimate for unincorporated places)",
                acs.page_url(yr, "acs5", g), src=ACS_SRC)
            # growth comes from the survey (row "pop_g5_acs", added by acs.metrics), never mixed into the estimates row
        try:
            zc.metrics(name.rsplit(", ", 1)[0].split(" (")[0], st_abbr, add, g)
        except Exception as e:  # noqa: BLE001
            M.log(f"{name}: Zillow city failed: {e}")
        cm_list = None
        if cm and cm.props:
            cm_list = cm.town(name.split(" (")[0], code[:2], add)
        sl = None
        if pr and pr.recs:
            try:
                sl = pr.town(name.split(" (")[0], code[:2], add)
            except Exception as e:  # noqa: BLE001
                M.log(f"{name}: property records failed: {e}")
        seen = {}
        for r in records:
            seen[r["metric"]] = r
        doc = location_json(g, list(seen.values()), list(M.TS), parents=counties + cbsas)
        doc["peer"], doc["failed"], doc["notes"] = "place", {}, []
        if p.get("also"):
            doc["also"] = p["also"]
            doc["notes"].append(f"{name} also extends into {', '.join(p['also'])}. Figures here use its main county only.")
        if cm_list:
            doc["cmbs"] = cm_list
        if sl:
            doc["sales"], doc["psf_years"] = sl["sales"], sl["psf_years"]
            doc["sales_through"] = sl.get("through_by_state")
        carry_over(doc)
        peers[doc["id"]] = "place"
        for k, v in doc["metrics"].items():
            if isinstance(v.get("value"), (int, float)):
                rank_pool.setdefault(("place", k), []).append((v["value"], doc["id"]))
        (DATA / "loc" / f"{doc['id']}.json").write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        pk = doc["metrics"].get("pop_k", {}).get("value")
        done[p["id"]] = round(pk * 1000) if pk else 0
        if len(done) % 500 == 0:
            print(f"  towns: {len(done)} ({time.time() - t0:.0f}s)", flush=True)
    M.log(f"Towns: {len(done)} town pages (places with {TOWN_MIN_POP:,}+ people, ACS {yr - 4}-{yr})")
    return done


def build_zips(acs, cpi, built_ids, county_to_cbsa, county_names, rank_pool, peers, cbp=None):
    """A page for every ZIP (ZCTA) with ZIP_MIN_POP+ residents: Census survey figures and Zillow by ZIP, opened next
    to its main county and metro. Returns {zip id: population}."""
    zc = Z.zip_county()
    if not zc:
        M.log("ZIPs: no ZIP-county file; ZIP pages skipped")
        return {}
    yr = None
    for y in (acs.latest, acs.latest - 1):
        data, _ = acs.load(y, "acs5", "zcta")
        if data:
            yr = y
            break
    if not yr:
        M.log("ZIPs: no ACS 5-year ZIP data; ZIP pages skipped")
        return {}
    zz = Z.ZipZillow() if "zillow" in S.enabled_set() else None  # Zillow can be switched off like the other company feeds
    if cbp is not None:
        try:
            cbp.load_zips()
        except Exception as e:  # noqa: BLE001
            M.log(f"ZIPs: ZIP Business Patterns failed: {e}")
            cbp = None
    done = {}
    for z, rec in data.items():
        pa = acs.clean(rec.get("B01003_001E")) or 0
        info = zc.get(z)
        if pa < Z.ZIP_MIN_POP or not info or f"county-{info['county']}" not in built_ids:
            continue
        county = info["county"]
        city = info.get("city")
        label = f"ZIP {z}" + (f" ({city[0]}, {city[1]})" if city else f", {county_names.get(county, county)}")
        g = M.Geo(label, "zcta", z, [county[:2]])
        g.label = label
        records, M.TS[:] = [], []

        def add(metric, value, period, url, g=g, src=None):
            if metric not in M.METRICS:
                return
            lab, unit, source, page = M.METRICS[metric]
            if src:
                source, page = src
            records.append({"location": g.label, "typed_as": g.label, "geo_level": "zcta", "geo_code": g.code,
                            "metric": metric, "label": lab, "value": None if value is None else round(value, 3),
                            "unit": unit, "period": period, "source": source, "source_page": page,
                            "request": M.redact(url or ""), "retrieved": M.NOW.strftime("%Y-%m-%d %H:%M")})
        try:
            acs.metrics(g, add, cpi)
        except Exception as e:  # noqa: BLE001
            M.log(f"{label}: ACS failed: {e}")
        add("pop_k", pa / 1000, f"{yr - 4}-{yr} ACS 5-year (ZIP Code Tabulation Area)", acs.page_url(yr, "acs5", g), src=ACS_SRC)
        try:
            zz and zz.metrics(z, add, g, S._series_metrics, S.ZILLOW_PAGE)
        except Exception as e:  # noqa: BLE001
            M.log(f"{label}: Zillow ZIP failed: {e}")
        if cbp is not None:
            try:
                cbp.metrics(g, add, pa / 1000)
            except Exception as e:  # noqa: BLE001
                M.log(f"{label}: ZIP Business Patterns failed: {e}")
        seen = {r["metric"]: r for r in records}
        parents = [f"county-{county}"] + ([f"cbsa-{county_to_cbsa[county]}"] if county in county_to_cbsa and
                                          f"cbsa-{county_to_cbsa[county]}" in built_ids else [])
        doc = location_json(g, list(seen.values()), list(M.TS), parents=parents)
        doc["peer"], doc["failed"] = "zcta", {}
        # how this ZIP maps to a county: shown on the scorecard, in verdicts and in the CSV
        doc["geo_basis"] = {"county": f"county-{county}", "county_name": county_names.get(county, county),
                            "share": info["share"], "how": info["how"],
                            "others": [[f"county-{c}", county_names.get(c, c), sh] for c, sh in info["others"]],
                            "county_fallback": "Inputs not published for ZIP codes (jobs, wages, permits, crime, "
                                               "supply) use the main county's figures, and are labelled where used."}
        carry_over(doc)
        doc["notes"] = [f"{label}: main county is {county_names.get(county, county)} ({info['share']}% by {info['how']})."
                        + (" Also in " + ", ".join(f"{county_names.get(c, c)} ({s}%)" for c, s in info["others"]) +
                           "; figures here use the main county only." if info["others"] else "")]
        peers[doc["id"]] = "zcta"
        for k, v in doc["metrics"].items():
            if isinstance(v.get("value"), (int, float)):
                rank_pool.setdefault(("zcta", k), []).append((v["value"], doc["id"]))
        (DATA / "loc" / f"{doc['id']}.json").write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        done[doc["id"]] = round(pa)
    M.log(f"ZIPs: {len(done):,} ZIP pages (ZIPs with {Z.ZIP_MIN_POP:,}+ residents, ACS {yr - 4}-{yr})")
    return done


# ------------------------------------------------------------------ last-good fallback and build health

LASTGOOD = HERE / "lastgood"  # the previous published site/data (restored by the workflow from the Actions cache)
CARRY_DAYS = 45  # a figure the source failed to supply is carried from the last good build for at most this long
CARRIED = {}  # step -> number of figures carried this build
AS_OF = {}  # step -> latest data period seen this build


def _age_days(stamp):
    try:
        return (M.NOW - dt.datetime.strptime(stamp[:16], "%Y-%m-%d %H:%M")).days
    except (TypeError, ValueError):
        return None


def carry_over(doc):
    """When a source failed this week, keep last week's figure for this page (marked 'cached' with the date it was
    first carried) instead of dropping it. Never for a figure that is now suppressed or no longer offered (a
    switched-off feed, a removed metric), and never past CARRY_DAYS."""
    f = LASTGOOD / "loc" / f"{doc['id']}.json"
    if not f.exists():
        return 0
    try:
        old = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    sup = doc.get("suppressed") or {}
    n = 0
    for k, v in (old.get("metrics") or {}).items():
        if k in doc["metrics"] or k in sup or k not in M.METRICS or not isinstance(v.get("value"), (int, float)):
            continue
        since = v.get("cached_since") or old.get("built")
        age = _age_days(since)
        if age is None or age > CARRY_DAYS:
            continue
        doc["metrics"][k] = dict(v, status="cached", cached_since=since)
        st = step_of(v.get("source", ""))
        CARRIED[st] = CARRIED.get(st, 0) + 1
        n += 1
    return n


_MON = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def period_key(p):
    """Sortable (year, month) for a period label like '2025', 'Q2 2026', 'Oct 2026', '2019-2023 ACS 5-year'."""
    p = str(p or "")
    ys = re.findall(r"(?<!\d)(19|20)(\d\d)(?!\d)", p)
    if not ys:
        return (0, 0)
    y = max(int(a + b) for a, b in ys)
    m = re.search(r"\bQ([1-4])\b", p)
    if m:
        return (y, int(m.group(1)) * 3)
    for w in re.findall(r"[A-Za-z]{3,}", p):
        if w[:3].lower() in _MON:
            return (y, _MON[w[:3].lower()])
    return (y, 12)


def note_as_of(doc):
    for v in doc["metrics"].values():
        if v.get("status") == "cached":
            continue
        st = step_of(v.get("source", ""))
        if st and period_key(v.get("period")) > period_key(AS_OF.get(st)):
            AS_OF[st] = v.get("period")


def write_sources_and_health(down, crime_on):
    """site/data/sources.json (the manifest plus this build's status for each source: the page footer and the CSV
    'Sources' section read it) and site/data/build_health.json (per source, per host and per saved file)."""
    man = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
    on = S.enabled_set()
    hosts = M.HEALTH["hosts"]
    files = M.HEALTH["files"]
    bls = getattr(M.bls_series, "stats", {}) or {}
    rows = []
    for src in man["sources"]:
        steps = src.get("steps") or []
        hs = src.get("hosts") or []
        fl = [f for f in files.values() if urllib.parse.urlsplit(f.get("url", "")).netloc in hs]
        rl = sum(hosts.get(h, {}).get("rate_limited", 0) for h in hs)
        if src["id"] == "bls":
            rl += bls.get("rate_limited", 0)
        carried = sum(CARRIED.get(st, 0) for st in steps)
        if src["id"] in S.OWNERS and src["id"] not in on:
            status = "off"
        elif src["id"] == "hud_usps":
            status = "not used"
        elif src["id"] == "fbi_cde" and not crime_on:
            status = "not pulled yet"
        elif steps and all(st in down for st in steps):
            status = "cached" if carried else "failed"
        elif rl:
            status = "rate_limited"
        elif carried or any(f.get("status") == "cached" for f in fl) or (src["id"] == "bls" and bls.get("fallback")):
            status = "cached"
        elif any(f.get("status") == "failed" for f in fl):
            status = "partial"
        else:
            status = "ok"
        fetched = max([f["fetched_at"] for f in fl if f.get("fetched_at")] or [None], key=lambda x: x or "")
        as_of = max((AS_OF.get(st) for st in steps if AS_OF.get(st)), key=period_key, default=None)
        rows.append(dict(src, status=status, as_of=as_of, fetched_at=fetched or (M.NOW.strftime("%Y-%m-%dT%H:%M:00Z")
                                                                               if status in ("ok", "rate_limited") else None),
                         carried=carried))
    built = M.NOW.strftime("%Y-%m-%d %H:%M")
    (DATA / "sources.json").write_text(json.dumps({"built": built, "checked": man.get("checked"), "sources": rows},
                                                  indent=1), encoding="utf-8")
    health = {"built": built, "carry_days": CARRY_DAYS,
              "sources": {r["id"]: {k: r[k] for k in ("status", "as_of", "fetched_at", "carried")} for r in rows},
              "bls": bls, "qcew_consistency": M.QCEW_CHECK, "hosts": hosts,
              "files": {k: {"status": v.get("status"), "fetched_at": v.get("fetched_at")} for k, v in sorted(files.items())},
              "down_steps": sorted(down)}
    (DATA / "build_health.json").write_text(json.dumps(health, indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="CBSA or county codes to build (testing)")
    a = ap.parse_args()

    M.KEYS = M.load_keys()
    M.CACHE = HERE / "cache"
    for need in ("bls", "census"):
        if not M.KEYS[need]:
            M.log(f"Missing {need} key: the national build needs it")

    print("Loading universe...", flush=True)
    pop = M.PopEst()
    geos, county_to_cbsa = build_universe(pop, a.only)
    for g in geos:
        g.typed = g.label
    print(f"{sum(g.level == 'cbsa' for g in geos)} metro/micro areas, {sum(g.level == 'county' for g in geos)} counties", flush=True)

    # swap market_pull's per-place fetchers for bulk ones; the maths stays shared
    per_series_fred = M.fred_obs
    M.fred_obs = bulk_fred_obs_factory(per_series_fred)
    M.qcew_year = bulk_qcew_year
    M.hud_metrics = bulk_hud_metrics
    M.bea_values = bulk_bea_values

    acs = BulkACS()
    acs.pop = pop

    print("Pulling BLS series...", flush=True)
    ids = ["CUUR0000SA0"]
    for g in geos:
        if g.level == "cbsa" and getattr(g, "micro", False):
            ids += [f"LAUMC{st}{g.code}00000003" for st in g.states]
        else:
            ids += M.ces_ids(g) + M.laus_ids(g)
    bls = M.bls_series(sorted(set(ids)), 2014, M.THIS_YEAR)
    cpi = M.annual(bls.get("CUUR0000SA0", []))
    M.qcew_metrics.cpi = cpi
    M.bea_metrics.cpi = cpi
    for g in geos:  # micro areas use LAUS "MC" codes
        if getattr(g, "micro", False):
            g_ids = [f"LAUMC{st}{g.code}00000003" for st in g.states]
            for i, sid in enumerate(g_ids):
                if sid in bls:
                    bls[M.laus_ids(g)[i]] = bls[sid]
    M.bls_metrics.cap = {}
    for kind, idf in (("ces", M.ces_ids), ("laus", M.laus_ids)):
        lasts = sorted(M.latest_month(bls[s])[0][:2] for g in geos if g.level == "cbsa" and not getattr(g, "micro", False)
                       for s in idf(g)[:1] if s in bls and M.latest_month(bls[s])[0])
        if lasts:
            M.bls_metrics.cap[kind] = lasts[len(lasts) // 2]  # the month most metros have reached

    # industry detail year: the newest year with private-industry detail for the US and for counties (BLS publishes
    # metro detail later; metros then add up their counties for that year, see qcew_metrics)
    yrs = [y for y in range(M.THIS_YEAR - 1, M.THIS_YEAR - 4, -1)
           if any(r.get("own_code") == "5" for r in (qcew_load_year(y).get("US000") or []))
           and county_detail_share(qcew_load_year(y)) > 0.8]
    M.qcew_metrics.detail_year = yrs[0] if yrs else None
    for y in range(M.THIS_YEAR - 1, M.THIS_YEAR - 3, -1):
        for a in ("US000", "C1258", "24005"):
            rows = qcew_load_year(y).get(a) or []
            own = sorted({(r.get("own_code"), r.get("industry_code")) for r in rows if r.get("industry_code") in ("10", "1022")})
            M.log(f"QCEW check {y} {a}: {len(rows)} rows; own/industry present for 10 and 1022: {own}")
    M.log(f"QCEW industry detail year: {M.qcew_metrics.detail_year}")
    permits = M.Permits()
    company = None
    if S.enabled():
        S.register()
        pass  # their metrics sit inside the pricing and GSA sections above
        company = S.company_metrics

    print("Pulling BDS, County Business Patterns, QWI, IRS migration, USAspending and FEMA...", flush=True)
    X.register()
    for sec, keys in SECTIONS:
        keys.extend(k for k in X.SECTION_ADDS.get(sec, []) if k not in keys)
    BETTER.update(X.BETTER)
    more = X.loaders(sorted({s for g in geos for s in g.states}))
    gone = X.unavailable(more)
    if gone:
        M.log(f"Left off this refresh because their source didn't load: {', '.join(gone)}")
        for k in gone:
            M.METRICS.pop(k, None)
        for sec, keys in SECTIONS:
            keys[:] = [k for k in keys if k not in gone]
        for lens in LENSES.values():
            lens["key"] = [k for k in lens["key"] if k not in gone]

    CR.register()
    BETTER.update(CR.BETTER)
    try:
        pv = f"POPESTIMATE{pop.vintage}"
        cr = CR.CrimeData({g.code: g.label for g in geos if g.level == "county"},
                          {r["STATE"].zfill(2) + r["COUNTY"].zfill(3): M.num(r.get(pv)) for r in pop.county_rows
                           if r.get("SUMLEV") == "050"})
    except Exception as e:  # noqa: BLE001
        M.log(f"Crime: failed to load ({e})")
        cr = None

    print("Reading CMBS loan filings from SEC EDGAR...", flush=True)
    try:
        cm = C.CMBS(pop.county_rows)
    except Exception as e:  # noqa: BLE001
        M.log(f"CMBS: failed to load ({e})")
        cm = None
    if cm and cm.props:
        C.register()
        SECTIONS.insert(next(i for i, (n, _) in enumerate(SECTIONS) if n.startswith("Federal")), (C.SECTION[0], list(C.SECTION[1])))
        BETTER.update(C.BETTER)
        LENSES["Office"]["key"].insert(4, "cmbs_office_occ")
        LENSES["Office"]["key"].append("cmbs_dlq")
        LENSES["Office"]["sections"].insert(1, C.SECTION[0])
        LENSES["Retail"]["key"] += ["cmbs_retail_occ"]


    print("Reading MD, NJ and DC property tax rolls...", flush=True)
    try:
        pr = PR.Parcels()
    except Exception as e:  # noqa: BLE001
        M.log(f"Property records: failed to load ({e})")
        pr = None
    if pr and pr.recs:
        PR.register()
        SECTIONS.insert(next(i for i, (n, _) in enumerate(SECTIONS) if n.startswith("Federal")), (PR.SECTION[0], list(PR.SECTION[1])))
        BETTER.update(PR.BETTER)
        LENSES["Office"]["key"][6:6] = ["prop_office_psf", "prop_office_sf"]
        LENSES["Office"]["sections"].insert(1, PR.SECTION[0])
        LENSES["Medical office"]["key"] += ["prop_medical_n"]
        LENSES["Retail"]["key"] += ["prop_retail_sf"]
        LENSES["Industrial"]["key"][4:4] = ["prop_ind_psf", "prop_ind_sf"]
        LENSES["Industrial"]["sections"].insert(1, PR.SECTION[0])

    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "loc").mkdir(exist_ok=True)
    names = {loc_id(g): g.label for g in geos}
    search = []
    t0 = time.time()
    rank_pool, peers, log_mark = {}, {}, len(M.LOG)
    steps_with_data = set()  # a step that produced nothing anywhere is reported as down for this build
    for i, g in enumerate(geos):
        records, M.TS[:] = [], []
        failed = {}
        holder = {}
        employment = []
        CURRENT["level"] = g.level

        def add(metric, value, period, url, g=g):
            label, unit, source, page = M.METRICS[metric]
            records.append({"location": g.label, "typed_as": g.label, "geo_level": g.level, "geo_code": g.code,
                            "metric": metric, "label": label, "value": None if value is None else round(value, 3),
                            "unit": unit, "period": period, "source": source, "source_page": page,
                            "request": M.redact(url or ""), "retrieved": M.NOW.strftime("%Y-%m-%d %H:%M")})

        for step, fn in (("population", lambda: pop.metrics(g, add)),
                         ("ACS", lambda: acs.metrics(g, add, cpi)),
                         ("BLS", lambda: M.bls_metrics(g, add, bls, employment)),
                         ("QCEW", lambda: M.qcew_metrics(g, add)),
                         ("permits", lambda: permits.metrics(g, add, acs)),
                         ("FRED", lambda: M.fred_metrics(g, add)),
                         ("HUD", lambda: M.hud_metrics(g, add)),
                         ("BEA", lambda: M.bea_metrics(g, add)),
                         ("Zillow, Redfin and Apartment List", lambda: company and company(g, add)),
                         ("CMBS", lambda: cm and cm.props and holder.__setitem__("cmbs", cm.metrics(g, add))),
                         ("FBI", lambda: cr and cr.metrics(g, add)),
                         ("property records", lambda: pr and pr.recs and holder.__setitem__("sales", pr.metrics(g, add))),
                         ("more", lambda: X.metrics(more, g, add, next((r["value"] for r in records
                                                                      if r["metric"] == "pop_k"), None))),
                         ("ACS 5-year", lambda: holder.__setitem__("acs5", acs5_pass(acs, g, cpi)))):
            try:
                fn()
            except Exception as e:
                M.log(f"{g.label}: {step} failed: {e}")
                failed[step] = str(e)[:160]
        for line in M.LOG[log_mark:]:  # company sources fail one at a time without raising
            mm = re.match(re.escape(g.label) + r": (Zillow|Redfin|AptList|FederalLeases|BDS|CBP|QWI|IRS|USAspending|FEMA) failed: (.*)", line.strip())
            if mm:
                failed[{"AptList": "Apartment List", "FederalLeases": "GSA"}.get(mm.group(1), mm.group(1))] = mm.group(2)[:160]
        seen = {}
        for r in records:
            seen[r["metric"]] = r
        parents = []
        if g.level == "county" and getattr(g, "cbsa", None):
            parents = [f"cbsa-{g.cbsa}"]
        doc = location_json(g, list(seen.values()), list(M.TS), parents)
        doc["notes"] = [n.strip() for n in M.LOG[log_mark:] if g.label in n]
        doc["failed"] = failed
        if getattr(g, "suppressed", None):
            doc["suppressed"] = {k: v for k, v in g.suppressed.items() if k not in doc["metrics"] or doc["metrics"][k].get("value") is None}
        carry_over(doc)
        if holder.get("cmbs"):
            doc["cmbs"] = holder["cmbs"]
        if holder.get("acs5"):
            doc["acs5"] = holder["acs5"]
        if holder.get("sales"):
            doc["sales"], doc["psf_years"] = holder["sales"]["sales"], holder["sales"]["psf_years"]
            doc["sales_through"] = holder["sales"].get("through_by_state")
        steps_with_data.update(step_of(r["source"]) for r in seen.values() if r["value"] is not None)
        note_as_of(doc)
        log_mark = len(M.LOG)
        peer = "us" if g.level == "us" else ("micro" if getattr(g, "micro", False) else "metro") if g.level == "cbsa" else "county"
        peers[doc["id"]] = peer
        doc["peer"] = peer
        for k, v in doc["metrics"].items():
            if peer != "us" and isinstance(v.get("value"), (int, float)):
                rank_pool.setdefault((peer, k), []).append((v["value"], doc["id"]))
        (DATA / "loc" / f"{doc['id']}.json").write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        if g.level != "us":
            pk = doc["metrics"].get("pop_k", {}).get("value")
            search.append({"id": doc["id"], "name": g.label, "type": ("micro" if getattr(g, "micro", False) else "metro") if g.level == "cbsa" else "county",
                           "go": [doc["id"]] + parents, "p": round(pk * 1000) if pk else 0})
        if i % 100 == 0:
            print(f"  {i + 1}/{len(geos)} {g.label} ({time.time() - t0:.0f}s)", flush=True)

    print("Building town pages...", flush=True)
    county_names = {g.code: g.label for g in geos if g.level == "county"}
    places = places_index(county_to_cbsa, {}, county_names)
    known = set(names)
    try:
        towns = build_towns(acs, cpi, cm, pr, places, known, rank_pool, peers, pop.vintage)
    except Exception as e:  # noqa: BLE001  towns are extra: never lose the rest of the build over them
        M.log(f"Towns: failed ({e}); town pages skipped")
        towns = {}

    print("Building ZIP pages...", flush=True)
    try:
        zip_pages = build_zips(acs, cpi, known, county_to_cbsa, county_names, rank_pool, peers, more.get("CBP"))
    except Exception as e:  # noqa: BLE001  ZIP pages are extra
        M.log(f"ZIPs: failed ({e}); ZIP pages skipped")
        zip_pages = {}

    # the list of ZIPs with pages, so a ZIP search never asks for a page that doesn't exist
    (DATA / "zips.json").write_text(json.dumps(sorted(i.split("-", 1)[1] for i in zip_pages), separators=(",", ":")), encoding="utf-8")

    print("Ranking every figure against its peers...", flush=True)
    ranks = {}  # id -> {metric: [rank, of]}  (1 = best: highest where higher is better, lowest where lower is better)
    pcts = {}  # id -> {metric: percentile 0-100 among its peers, low value = 0}; every metric, for the summary scores
    for (peer, k), vals in rank_pool.items():
        if len(vals) >= 5:
            srt = sorted(v for v, _ in vals)
            import bisect
            for v, lid in vals:
                lo, hi = bisect.bisect_left(srt, v), bisect.bisect_right(srt, v)
                pcts.setdefault(lid, {})[k] = round(((lo + hi - 1) / 2) / (len(srt) - 1) * 100, 1)
    for (peer, k), vals in rank_pool.items():
        b = BETTER.get(k, 0)
        if len(vals) < 5 or not b:  # neutral metrics (sizes, prices, supply, concentration) get no rank
            continue
        vals.sort(key=lambda x: -x[0] * b)
        n, prev, r = len(vals), None, 0
        for pos, (v, lid) in enumerate(vals, 1):
            if v != prev:
                r, prev = pos, v
            ranks.setdefault(lid, {})[k] = [r, n]
    for lid in set(ranks) | set(pcts):
        rk = ranks.get(lid, {})
        f = DATA / "loc" / f"{lid}.json"
        doc = json.loads(f.read_text(encoding="utf-8"))
        doc["peer"] = peers.get(lid)
        for k, (r, n) in rk.items():
            doc["metrics"][k]["rank"], doc["metrics"][k]["of"] = r, n
        for k, pc in pcts.get(lid, {}).items():
            if k in doc["metrics"]:
                doc["metrics"][k]["pct"] = pc
        f.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")

    print("Finding similar places for 'Compare to peers'...", flush=True)
    try:
        add_peers(rank_pool, peers)
    except Exception as e:  # noqa: BLE001
        M.log(f"Peers: failed ({e})")

    print("Writing statewide screening files...", flush=True)
    try:
        write_screens()
    except Exception as e:  # noqa: BLE001  the screener is extra: never lose the rest of the build over it
        M.log(f"Screener: failed ({e})")

    print("Building town lookup...", flush=True)
    county_entry_names = {e["name"].lower() for e in search if e["type"] == "county"}
    for p in places:
        p["go"] = [x for x in p["go"] if x in known]
        if p["id"] in towns:  # a town with its own page: open it first, with its county and metro beside it
            p["go"] = [p["id"]] + p["go"]
            p["p"] = towns[p["id"]]
        # "Baltimore city, MD" is both a place and a county: keep the county entry only
        if p["go"] and p["name"].lower() not in county_entry_names:
            search.append(p)
    (DATA / "search.json").write_text(json.dumps(search, separators=(",", ":")), encoding="utf-8")
    print("Building the name lookup for places that aren't Census towns...", flush=True)
    try:
        searchable = {f"{e['name'].split(' (')[0].rsplit(', ', 1)[0].lower()}|{e['name'].rsplit(', ', 1)[-1][:2].lower()}"
                      for e in search if e["type"] == "place"}
        Z.aliases(searchable, {i.split("-", 1)[1] for i in zip_pages}, set(towns), DATA / "alias")
    except Exception as e:  # noqa: BLE001
        M.log(f"Name lookup: failed ({e})")
    meta = {"built": M.NOW.strftime("%Y-%m-%d %H:%M"),
            "metrics": {k: {"label": v[0], "unit": v[1], "source": v[2], "page": v[3], "step": step_of(v[2]),
                            "better": BETTER.get(k, 0)} for k, v in M.METRICS.items()},
            "sections": SECTIONS, "blind_spots": BLIND_SPOTS, "lenses": LENSES,
            "down": sorted(({step_of(v[2]) for v in M.METRICS.values()} - steps_with_data - {""}
                   - (set() if company else {"Zillow", "Redfin", "Apartment List", "GSA"})
                   - (set() if cr and cr.last else {"FBI"}))  # crime file not pulled yet: its own state, not "down"
                   | ({step_of(M.METRICS[k][2]) for k in ("unemp", "job_g1")} - {""}
                      if getattr(M.bls_series, "stats", {}).get("missing") else set())),
            "notes": [n for n in M.LOG if not any(c.label in n for c in geos)][-200:]}
    meta["cached"] = {k: v for k, v in CARRIED.items() if k}
    (DATA / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    try:
        write_sources_and_health(set(meta["down"]), bool(cr and cr.last))
    except Exception as e:  # noqa: BLE001
        M.log(f"Build health: failed ({e})")
    (HERE / "build_log.txt").write_text("\n".join(M.LOG), encoding="utf-8")
    print(f"Done: {len(geos)} locations, {len(search)} search entries, in {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
