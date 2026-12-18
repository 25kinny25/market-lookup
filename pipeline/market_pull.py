"""
Market screening data pull (week 1).

Type one or more US locations (metro areas or counties). For each one, and for the
US as a benchmark, this pulls demand and supply metrics from free government data,
with the source, the period each number covers, and the exact request it came from.

    python market_pull.py "Raleigh, NC" "Charleston, SC" "Baltimore County, MD"
    python market_pull.py --file locations.txt
    python market_pull.py "cbsa:39580" "county:24005"      (codes work too)

Outputs go in ./output: an Excel workbook (Scorecard, Detail, Log sheets), a long CSV,
and the three CSVs the online scorecard reads (markets.csv, employment.csv, sources.csv).

API keys live in config.ini next to this script (see config.example.ini). They are
never printed, and they are removed from every URL written to the outputs.

Sources
  Census Population Estimates (Vintage files)   population, growth, domestic and international migration
  Census ACS 1-year (5-year for small counties) households, median household income, age 65+
  BLS Current Employment Statistics (metro)     total jobs, 12-month job growth, jobs since 2019
  BLS QCEW                                      office-using and healthcare jobs, average pay, county jobs
  BLS LAUS                                      unemployment rate
  BLS CPI-U                                     inflation adjustment for income
  Census Building Permits Survey (county files) housing units permitted
  BEA Regional (CAINC1), optional               per-capita personal income
  FRED (St. Louis Fed), optional key             house prices (FHFA), listing prices and inventory (Realtor.com),
                                                 real GDP (BEA), housing cost level (BEA price parities), rates
  HUD Fair Market Rents, optional token          2-bedroom rent benchmark and its 1- and 5-year trend

Trends: besides levels, each location gets compound annual growth rates, momentum (is growth speeding up
or slowing down), and the gap to the US for every metric. A Time series sheet holds the yearly or monthly
history behind each trend.
"""

import argparse
import configparser
import csv
import datetime as dt
import difflib
import email.utils
import io
import hashlib
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
OUT = HERE / "output"
NOW = dt.datetime.now()
THIS_YEAR = NOW.year
UA = {"User-Agent": "market-screening-script/1.0 (python urllib)"}

STATES = {  # abbr: (fips, name)
    "AL": ("01", "Alabama"), "AK": ("02", "Alaska"), "AZ": ("04", "Arizona"), "AR": ("05", "Arkansas"),
    "CA": ("06", "California"), "CO": ("08", "Colorado"), "CT": ("09", "Connecticut"), "DE": ("10", "Delaware"),
    "DC": ("11", "District of Columbia"), "FL": ("12", "Florida"), "GA": ("13", "Georgia"), "HI": ("15", "Hawaii"),
    "ID": ("16", "Idaho"), "IL": ("17", "Illinois"), "IN": ("18", "Indiana"), "IA": ("19", "Iowa"),
    "KS": ("20", "Kansas"), "KY": ("21", "Kentucky"), "LA": ("22", "Louisiana"), "ME": ("23", "Maine"),
    "MD": ("24", "Maryland"), "MA": ("25", "Massachusetts"), "MI": ("26", "Michigan"), "MN": ("27", "Minnesota"),
    "MS": ("28", "Mississippi"), "MO": ("29", "Missouri"), "MT": ("30", "Montana"), "NE": ("31", "Nebraska"),
    "NV": ("32", "Nevada"), "NH": ("33", "New Hampshire"), "NJ": ("34", "New Jersey"), "NM": ("35", "New Mexico"),
    "NY": ("36", "New York"), "NC": ("37", "North Carolina"), "ND": ("38", "North Dakota"), "OH": ("39", "Ohio"),
    "OK": ("40", "Oklahoma"), "OR": ("41", "Oregon"), "PA": ("42", "Pennsylvania"), "RI": ("44", "Rhode Island"),
    "SC": ("45", "South Carolina"), "SD": ("46", "South Dakota"), "TN": ("47", "Tennessee"), "TX": ("48", "Texas"),
    "UT": ("49", "Utah"), "VT": ("50", "Vermont"), "VA": ("51", "Virginia"), "WA": ("53", "Washington"),
    "WV": ("54", "West Virginia"), "WI": ("55", "Wisconsin"), "WY": ("56", "Wyoming"),
}
NAME_TO_ABBR = {v[1].lower(): k for k, v in STATES.items()}
FIPS_TO_ABBR = {v[0]: k for k, v in STATES.items()}

# Metric catalogue: key -> (label, unit, source name, documentation page)
METRICS = {
    "pop_k": ("Population (thousands)", "thousands", "Census Population Estimates", "https://www.census.gov/programs-surveys/popest.html"),
    "pop_g5": ("Population growth, 5 years", "%", "Census Population Estimates", "https://www.census.gov/programs-surveys/popest.html"),
    "pop_g5_acs": ("Population change between two Census surveys about 5 years apart (ACS)", "%", "Census American Community Survey",
                   "https://www.census.gov/programs-surveys/acs"),
    "college_share": ("College and graduate students as a share of residents", "%", "Census ACS (B14007)",
                      "https://data.census.gov/table?q=B14007"),
    "pop_g10": ("Population growth, 10 years", "%", "Census Population Estimates", "https://www.census.gov/programs-surveys/popest.html"),
    "net_mig_per1k": ("Net domestic migration per 1,000 residents per year", "per 1,000", "Census Population Estimates", "https://www.census.gov/programs-surveys/popest.html"),
    "intl_mig_per1k": ("Net international migration per 1,000 residents per year", "per 1,000", "Census Population Estimates", "https://www.census.gov/programs-surveys/popest.html"),
    "households_k": ("Households (thousands)", "thousands", "Census ACS (B11001)", "https://data.census.gov/table?q=B11001"),
    "hh_g5": ("Household growth, about 5 years", "%", "Census ACS (B11001)", "https://data.census.gov/table?q=B11001"),
    "med_hhi": ("Median household income", "$", "Census ACS (B19013)", "https://data.census.gov/table?q=B19013"),
    "inc_g5_real": ("Real median household income growth, about 5 years", "%", "Census ACS (B19013) and BLS CPI-U", "https://data.census.gov/table?q=B19013"),
    "age65_g5": ("Growth in residents aged 65+, about 5 years", "%", "Census ACS (B01001)", "https://data.census.gov/table?q=B01001"),
    "age65_share": ("Share of population aged 65+", "%", "Census ACS (B01001)", "https://data.census.gov/table?q=B01001"),
    "ba_share": ("Adults 25+ with a bachelor's degree or higher", "%", "Census ACS (B15003, B06009 or S1501)", "https://data.census.gov/table?q=S1501"),
    "ba_share_chg": ("Change in bachelor's-degree share, about 5 years", "pts", "Census ACS (B15003, B06009 or S1501)", "https://data.census.gov/table?q=S1501"),
    "median_age": ("Median age", "years", "Census ACS (B01002)", "https://data.census.gov/table?q=B01002"),
    "lfpr": ("Labor force participation, age 16+", "%", "Census ACS (B23025)", "https://data.census.gov/table?q=B23025"),
    "wfh_share": ("Workers who work from home", "%", "Census ACS (B08301)", "https://data.census.gov/table?q=B08301"),
    "renter_share": ("Households that rent", "%", "Census ACS (B25003)", "https://data.census.gov/table?q=B25003"),
    "rental_vacancy": ("Rental vacancy rate", "%", "Census ACS (B25003, B25004)", "https://data.census.gov/table?q=B25004"),
    "median_rent": ("Median gross rent", "$/month", "Census ACS (B25064)", "https://data.census.gov/table?q=B25064"),
    "rent_g5_real": ("Real median gross rent growth, about 5 years", "%", "Census ACS (B25064) and BLS CPI-U", "https://data.census.gov/table?q=B25064"),
    "home_value": ("Median owner-occupied home value", "$", "Census ACS (B25077)", "https://data.census.gov/table?q=B25077"),
    "rent_to_income": ("Median rent as share of median household income", "%", "Census ACS (B25064, B19013)", "https://data.census.gov/table?q=B25064"),
    "jobs_k": ("Nonfarm jobs (thousands)", "thousands", "BLS Current Employment Statistics", "https://www.bls.gov/sae/"),
    "job_g1_annual": ("Job growth, latest full year (QCEW annual average, all jobs)", "%", "BLS QCEW (Quarterly Census of Employment and Wages)", "https://www.bls.gov/cew/"),
    "job_g1": ("Job growth, last 12 months (BLS monthly survey, metros and US)", "%", "BLS Current Employment Statistics", "https://www.bls.gov/sae/"),
    "job_g5": ("Job growth since 2019", "%", "BLS Current Employment Statistics (metros, US); BLS QCEW (counties)", "https://www.bls.gov/sae/"),
    "job_g10": ("Job growth, 10 years", "%", "BLS Current Employment Statistics", "https://www.bls.gov/sae/"),
    "office_jobs_g5": ("Office-using job growth since 2019 (private information, finance, professional services)", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "office_jobs_g1": ("Office-using job growth, 1 year", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "office_jobs_g10": ("Office-using job growth, 10 years", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "health_jobs_g1": ("Healthcare job growth, 1 year", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "health_jobs_g10": ("Healthcare job growth, 10 years", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "fed_jobs_share": ("Federal government share of all jobs", "%", "BLS QCEW (federal ownership)", "https://www.bls.gov/cew/"),
    "fed_lq": ("Federal job concentration vs US (location quotient, US = 1.0)", "ratio", "BLS QCEW", "https://www.bls.gov/cew/"),
    "top_lq": ("Most concentrated industry vs US (location quotient, US = 1.0)", "ratio", "BLS QCEW", "https://www.bls.gov/cew/"),
    "office_jobs_share": ("Office-using share of private jobs", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "office_jobs_k": ("Office-using jobs (size of the office tenant base)", "thousands", "BLS QCEW", "https://www.bls.gov/cew/"),
    "health_jobs_g5": ("Healthcare job growth since 2019 (private NAICS 62)", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "retail_jobs_g5": ("Retail trade job growth since 2019 (private NAICS 44-45)", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "industrial_jobs_g5": ("Industrial job growth since 2019 (manufacturing, wholesale, transportation and warehousing)", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "leisure_jobs_g5": ("Leisure and hospitality job growth since 2019", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "estabs_g5": ("Private business establishments, growth since 2019", "%", "BLS QCEW", "https://www.bls.gov/cew/"),
    "avg_pay_g5_real": ("Real average annual pay growth since 2019", "%", "BLS QCEW and CPI-U", "https://www.bls.gov/cew/"),
    "avg_pay": ("Average annual pay, all jobs", "$", "BLS QCEW", "https://www.bls.gov/cew/"),
    "unemp": ("Unemployment rate", "%", "BLS Local Area Unemployment Statistics", "https://www.bls.gov/lau/"),
    "unemp_chg": ("Unemployment rate change, 12 months", "pts", "BLS Local Area Unemployment Statistics", "https://www.bls.gov/lau/"),
    "permits_per1k": ("Housing units permitted per 1,000 residents per year", "per 1,000", "Census Building Permits Survey", "https://www.census.gov/construction/bps/"),
    "permits_units": ("Housing units permitted, latest year", "count", "Census Building Permits Survey", "https://www.census.gov/construction/bps/"),
    "permits_g1": ("Housing units permitted, change vs prior year", "%", "Census Building Permits Survey", "https://www.census.gov/construction/bps/"),
    "permits_g5": ("Housing units permitted, change vs 5 years earlier", "%", "Census Building Permits Survey", "https://www.census.gov/construction/bps/"),
    "permits_mf_share": ("Share of permitted units in apartment buildings (5+ units)", "%", "Census Building Permits Survey", "https://www.census.gov/construction/bps/"),
    "permits_per_new_hh": ("Housing units permitted per household added", "ratio", "Census Building Permits Survey and ACS", "https://www.census.gov/construction/bps/"),
    "pop_cagr5": ("Population growth per year (CAGR), 5 years", "%/yr", "Census Population Estimates", "https://www.census.gov/programs-surveys/popest.html"),
    "pop_g1": ("Population growth, latest year", "%", "Census Population Estimates", "https://www.census.gov/programs-surveys/popest.html"),
    "pop_accel": ("Population momentum: latest year minus 5-year CAGR", "pts", "Census Population Estimates", "https://www.census.gov/programs-surveys/popest.html"),
    "job_cagr": ("Job growth per year (CAGR) since 2019", "%/yr", "BLS Current Employment Statistics", "https://www.bls.gov/sae/"),
    "job_g1_prior": ("Job growth, the 12 months before that (BLS monthly survey)", "%", "BLS Current Employment Statistics", "https://www.bls.gov/sae/"),
    "job_accel": ("Job momentum: last 12 months minus the 12 months before (BLS monthly survey)", "pts", "BLS Current Employment Statistics", "https://www.bls.gov/sae/"),
    "hpi_g1": ("House price growth, 1 year (FHFA)", "%", "FHFA House Price Index via FRED", "https://fred.stlouisfed.org/"),
    "hpi_cagr5": ("House price growth per year (CAGR), 5 years (FHFA)", "%/yr", "FHFA House Price Index via FRED", "https://fred.stlouisfed.org/"),
    "list_price": ("Median home listing price", "$", "Realtor.com via FRED", "https://fred.stlouisfed.org/"),
    "list_price_g1": ("Median listing price change, 12 months", "%", "Realtor.com via FRED", "https://fred.stlouisfed.org/"),
    "inventory_g1": ("Active home listings change, 12 months", "%", "Realtor.com via FRED", "https://fred.stlouisfed.org/"),
    "gdp_cagr5": ("Real GDP growth per year (CAGR), 5 years", "%/yr", "BEA GDP by county and metro (BEA API, or FRED if no BEA key)", "https://fred.stlouisfed.org/"),
    "rpp_all": ("Overall price level (Regional Price Parity, US = 100)", "index", "BEA Regional Price Parities via FRED", "https://fred.stlouisfed.org/"),
    "hpi_g10": ("House price growth, 10 years (FHFA)", "%", "FHFA House Price Index via FRED", "https://fred.stlouisfed.org/"),
    "pcpi_g10": ("Per-capita personal income growth, 10 years (nominal)", "%", "BEA Regional (CAINC1)", "https://apps.bea.gov/regional/"),
    "pcpi_g5_real": ("Real per-capita personal income growth, 5 years", "%", "BEA Regional (CAINC1) and BLS CPI-U", "https://apps.bea.gov/regional/"),
    "cpi_g1": ("Consumer prices, 12-month change (US CPI-U)", "%", "BLS Consumer Price Index", "https://www.bls.gov/cpi/"),
    "rpp_housing": ("Housing cost level (US = 100)", "index", "BEA Regional Price Parities via FRED", "https://fred.stlouisfed.org/"),
    "mortgage30": ("30-year mortgage rate (US)", "%", "Freddie Mac via FRED", "https://fred.stlouisfed.org/series/MORTGAGE30US"),
    "mortgage30_chg": ("30-year mortgage rate change, 12 months (US)", "pts", "Freddie Mac via FRED", "https://fred.stlouisfed.org/series/MORTGAGE30US"),
    "treasury10": ("10-year Treasury yield (US)", "%", "US Treasury via FRED", "https://fred.stlouisfed.org/series/DGS10"),
    "fmr_2br": ("HUD Fair Market Rent, 2-bedroom", "$/month", "HUD Fair Market Rents", "https://www.huduser.gov/portal/datasets/fmr.html"),
    "fmr_1br": ("HUD Fair Market Rent, 1-bedroom", "$/month", "HUD Fair Market Rents", "https://www.huduser.gov/portal/datasets/fmr.html"),
    "fmr_g1": ("2-bedroom Fair Market Rent change, 1 year", "%", "HUD Fair Market Rents", "https://www.huduser.gov/portal/datasets/fmr.html"),
    "fmr_cagr5": ("2-bedroom Fair Market Rent growth per year (CAGR), 5 years", "%/yr", "HUD Fair Market Rents", "https://www.huduser.gov/portal/datasets/fmr.html"),
    "pcpi": ("Per-capita personal income", "$", "BEA Regional (CAINC1)", "https://apps.bea.gov/regional/"),
    "pcpi_g5": ("Per-capita personal income growth, 5 years (nominal)", "%", "BEA Regional (CAINC1)", "https://apps.bea.gov/regional/"),
}

LOG = []
TS = []  # time series rows: location, series, date, value, source


def ts_add(geo, series, points, source):
    for d, v in points:
        if v is not None:
            TS.append({"location": geo.label, "series": series, "date": str(d), "value": round(v, 3), "source": source})


def cagr(a, b, years):
    if a is None or b in (None, 0) or years <= 0 or a / b <= 0:
        return None
    return ((a / b) ** (1 / years) - 1) * 100


def log(msg):
    msg = redact(str(msg))  # never write an API key into the published build log
    LOG.append(msg)
    print("  " + msg, flush=True)


# --------------------------------------------------------------------------- keys and http

def load_keys():
    cfg = configparser.ConfigParser()
    cfg.read(HERE / "config.ini")
    k = cfg["keys"] if cfg.has_section("keys") else {}
    keys = {
        "census": (k.get("census", "") or os.environ.get("CENSUS_API_KEY", "")).strip(),
        "bls": (k.get("bls", "") or os.environ.get("BLS_API_KEY", "")).strip(),
        "bea": (k.get("bea", "") or os.environ.get("BEA_API_KEY", "")).strip(),
        "fred": (k.get("fred", "") or os.environ.get("FRED_API_KEY", "")).strip(),
        "hud": (k.get("hud", "") or os.environ.get("HUD_API_TOKEN", "")).strip(),
    }
    return keys


KEYS = {}


def redact(url):
    for v in KEYS.values():
        if v:
            url = url.replace(v, "YOUR_KEY")
    return url


# What every download did this build, for site/data/build_health.json: per host (answers, retries, rate limits,
# failures) and per saved file (fresh download, confirmed unchanged, served from an older copy, failed).
HEALTH = {"hosts": {}, "files": {}}


def _host_stat(url, what):
    h = urllib.parse.urlsplit(url).netloc or "?"
    d = HEALTH["hosts"].setdefault(h, {"ok": 0, "retried": 0, "rate_limited": 0, "failed": 0})
    d[what] += 1


def _iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pause(i, retry_after=None):
    """Exponential backoff with jitter, so retries from many requests don't arrive in step. A server's own
    Retry-After (seconds) is honoured up to two minutes."""
    base = 3 * 2 ** i
    if retry_after:
        try:
            base = max(base, min(120, float(retry_after)))
        except ValueError:
            pass
    time.sleep(base + random.uniform(0, base / 2))


LAST_HEADERS = {}  # response headers of the last successful http() call (ETag, Last-Modified)


def http(url, data=None, headers=None, tries=5, timeout=90):
    h = dict(UA)
    if headers:
        h.update(headers)
    last = None
    for i in range(tries):
        retry_after = None
        try:
            req = urllib.request.Request(url, data=data, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                LAST_HEADERS.clear()
                LAST_HEADERS.update({k.lower(): v for k, v in r.headers.items()})
                body = r.read()
                _host_stat(url, "ok")
                return r.status, body
        except urllib.error.HTTPError as e:
            if e.code in (400, 404, 204, 304):
                _host_stat(url, "ok")
                try:
                    return e.code, e.read()
                except Exception:
                    return e.code, b""
            if e.code == 429:
                _host_stat(url, "rate_limited")
            retry_after = e.headers.get("Retry-After") if e.headers else None
            last = e  # 429 and 5xx: the server is busy, wait longer each time
        except Exception as e:  # network hiccup
            last = e
        if i < tries - 1:
            _host_stat(url, "retried")
            _pause(i, retry_after)
    _host_stat(url, "failed")
    raise RuntimeError(f"request failed: {redact(url)} ({last})")


def _save(p, body, etag=None):
    """Write a downloaded file in one step (a half-written file is never left behind) and remember its ETag."""
    tmp = p.with_name(p.name + ".part")
    tmp.write_bytes(body)
    os.replace(tmp, p)
    tag = p.with_name(p.name + ".etag")
    if etag:
        tag.write_text(etag)
    elif tag.exists():
        tag.unlink()


def cached(url, name, max_age_days=30):
    """Download a file and keep it in ./cache. A cached copy is never trusted blindly: unless it is a
    closed historical file (max_age_days >= 3650), the source is asked whether it changed since we saved
    it (If-None-Match with the saved ETag, and If-Modified-Since), so a re-release at the same address is
    always picked up. max_age_days is the hard limit after which the file is downloaded again regardless.
    Whenever a download fails and an older copy exists, the older copy is used and the build health says so."""
    CACHE.mkdir(exist_ok=True)
    p = CACHE / name
    have = p.exists() and p.stat().st_size > 0
    rec = HEALTH["files"].setdefault(name, {"url": redact(url)})

    def done(status, body):
        rec["status"] = status
        rec["fetched_at"] = _iso(p.stat().st_mtime) if p.exists() else None
        return body

    if have and (time.time() - p.stat().st_mtime) < max_age_days * 86400:
        if max_age_days >= 3650 or (time.time() - p.stat().st_mtime) < 6 * 3600:
            return done("reused", p.read_bytes())
        since = email.utils.formatdate(p.stat().st_mtime, usegmt=True)
        cond = {"If-Modified-Since": since}
        tag = p.with_name(p.name + ".etag")
        if tag.exists():
            cond["If-None-Match"] = tag.read_text().strip()
        try:
            status, body = http(url, headers=cond, tries=3)
        except RuntimeError:
            log(f"Could not check {redact(url)} for a newer release; using the copy saved {since}")
            return done("cached", p.read_bytes())
        if status == 304:
            os.utime(p)  # the source confirmed our copy is its latest release
            return done("unchanged", p.read_bytes())
        if status != 200 or not body:
            log(f"{redact(url)} answered {status}; using the copy saved {since}")
            return done("cached", p.read_bytes())
        _save(p, body, LAST_HEADERS.get("etag"))
        return done("fresh", body)
    try:
        status, body = http(url)
    except RuntimeError:
        if have:
            log(f"Could not refresh {redact(url)}; using an older saved copy")
            return done("cached", p.read_bytes())
        done("failed", None)
        raise
    if status != 200 or not body:
        if have:
            log(f"Could not refresh {redact(url)}; using an older saved copy")
            return done("cached", p.read_bytes())
        return done("failed", None)
    _save(p, body, LAST_HEADERS.get("etag"))
    return done("fresh", body)


def num(x):
    try:
        if x is None:
            return None
        s = str(x).replace(",", "").strip()
        if s in ("", "-", "(D)", "(NA)", "N"):
            return None
        return float(s)
    except ValueError:
        return None


def pct(a, b):
    if a is None or b in (None, 0):
        return None
    return (a / b - 1) * 100


# --------------------------------------------------------------------------- Census population estimates

class PopEst:
    """Vintage population estimate files: metro/micro areas and counties."""

    def __init__(self):
        self.vintage = None
        self.cbsa_rows = []
        self.county_rows = []
        self.cbsa_url = self.county_url = None
        for v in range(THIS_YEAR - 1, THIS_YEAR - 4, -1):
            base = f"https://www2.census.gov/programs-surveys/popest/datasets/2020-{v}"
            cu = f"{base}/metro/totals/cbsa-est{v}-alldata.csv"
            ku = f"{base}/counties/totals/co-est{v}-alldata.csv"
            cb = cached(cu, f"cbsa-est{v}-alldata.csv", 180)
            kb = cached(ku, f"co-est{v}-alldata.csv", 180)
            if cb and kb:
                self.vintage = v
                self.cbsa_url, self.county_url = cu, ku
                self.cbsa_rows = list(csv.DictReader(io.StringIO(cb.decode("latin-1"))))
                self.county_rows = list(csv.DictReader(io.StringIO(kb.decode("latin-1"))))
                log(f"Population estimates: Vintage {v} loaded")
                break
        if not self.vintage:
            log("Population estimates: could not download a recent vintage")

    URL_2010S = "https://www2.census.gov/programs-surveys/popest/datasets/2010-2019/counties/totals/co-est2019-alldata.csv"

    def pop_10yr_ago(self, geo, v):
        """Population 10 years before vintage v, from the 2010s series. Metros are summed from today's
        counties so the boundary matches; places whose counties changed since (e.g. Connecticut) get none."""
        y = v - 10
        if y > 2019:
            return None, None
        if not hasattr(self, "_old"):
            body = cached(self.URL_2010S, "co-est2019-alldata.csv", 3650)
            self._old = {}
            if body:
                for r in csv.DictReader(io.StringIO(body.decode("latin-1"))):
                    key = "us-" + r["STATE"].zfill(2) if r.get("SUMLEV") == "040" else r["STATE"].zfill(2) + r["COUNTY"].zfill(3)
                    self._old[key] = r
        def one(key):
            r = self._old.get(key)
            return num(r.get(f"POPESTIMATE{y}")) if r else None
        if geo.level == "county":
            return one(geo.code), y
        if geo.level == "cbsa":
            vals = [one(c) for c in (geo.counties or [])]
            return (sum(vals), y) if vals and None not in vals else (None, None)
        if geo.level == "us":
            vals = [one(k) for k in self._old if k.startswith("us-")]
            return (sum(v for v in vals if v), y) if vals else (None, None)
        return None, None

    def cbsa_list(self):
        return [r for r in self.cbsa_rows if r.get("LSAD", "").endswith("Statistical Area") and not r.get("MDIV")]

    def counties_of(self, cbsa):
        out = []
        for r in self.cbsa_rows:
            if r.get("CBSA") == cbsa and r.get("STCOU"):
                out.append(r["STCOU"].zfill(5))
        return sorted(set(out))

    def row_for(self, geo):
        if geo.level == "cbsa":
            for r in self.cbsa_list():
                if r["CBSA"] == geo.code:
                    return r, self.cbsa_url
        elif geo.level == "county":
            for r in self.county_rows:
                if r.get("SUMLEV") == "050" and r["STATE"].zfill(2) + r["COUNTY"].zfill(3) == geo.code:
                    return r, self.county_url
        elif geo.level == "us":
            states = [r for r in self.county_rows if r.get("SUMLEV") == "040"]
            agg = {}
            for r in states:
                for k, v in r.items():
                    n = num(v)
                    if n is not None and re.match(r"^[A-Z_]+\d{4}$", k):
                        agg[k] = agg.get(k, 0) + n
            return agg, self.county_url
        return None, None

    def metrics(self, geo, add):
        if not self.vintage:
            return
        r, url = self.row_for(geo)
        if not r:
            log(f"{geo.name}: not found in population estimates")
            return
        v = self.vintage
        p_now, p_base = num(r.get(f"POPESTIMATE{v}")), num(r.get(f"POPESTIMATE{v - 5}"))
        if p_base is None:
            p_base = num(r.get("POPESTIMATE2020"))
            base_year = 2020
        else:
            base_year = v - 5
        period_now = f"July 1, {v} (Vintage {v})"
        add("pop_k", p_now / 1000 if p_now else None, period_now, url)
        add("pop_g5", pct(p_now, p_base), f"{base_year}-{v}", url)
        add("pop_cagr5", cagr(p_now, p_base, v - base_year), f"{base_year}-{v}", url)
        p_prev = num(r.get(f"POPESTIMATE{v - 1}"))
        g1 = pct(p_now, p_prev)
        add("pop_g1", g1, f"{v - 1}-{v}", url)
        c5 = cagr(p_now, p_base, v - base_year)
        if g1 is not None and c5 is not None:
            add("pop_accel", g1 - c5, f"{v - 1}-{v} vs {base_year}-{v}", url)
        ts_add(geo, "Population", [(y, num(r.get(f"POPESTIMATE{y}"))) for y in range(2020, v + 1)], "Census Population Estimates")
        yrs = range(2021, v + 1)
        pops = [num(r.get(f"POPESTIMATE{y}")) for y in yrs]
        dom = [num(r.get(f"DOMESTICMIG{y}")) for y in yrs]
        intl = [num(r.get(f"INTERNATIONALMIG{y}")) for y in yrs]
        if all(x is not None for x in pops + dom):
            avg_pop = sum(pops) / len(pops)
            if geo.level != "us":  # moves within the US cancel out nationally
                add("net_mig_per1k", sum(dom) / len(dom) / avg_pop * 1000, f"2021-{v} average", url)
        if all(x is not None for x in pops + intl):
            avg_pop = sum(pops) / len(pops)
            add("intl_mig_per1k", sum(intl) / len(intl) / avg_pop * 1000, f"2021-{v} average", url)
        p10, y10 = self.pop_10yr_ago(geo, v)
        if p10:
            add("pop_g10", pct(p_now, p10), f"{y10}-{v} (2010s and 2020s estimate series)",
                url + " | " + self.URL_2010S)
        geo.pop_now = p_now
        geo.pep_by_year = {y: num(r.get(f"POPESTIMATE{y}")) for y in range(2020, v + 1)}


# --------------------------------------------------------------------------- geography

class Geo:
    def __init__(self, name, level, code, states, typed=None):
        self.name, self.level, self.code, self.states = name, level, code, states
        self.typed = typed or name
        self.counties = []
        self.pop_now = None

    @property
    def state_label(self):
        return "-".join(FIPS_TO_ABBR.get(s, s) for s in self.states)


def acs_catalog(year, kind):
    """List of (code, name) from the ACS API for CBSAs or counties."""
    if kind == "cbsa":
        q = {"get": "NAME", "for": "metropolitan statistical area/micropolitan statistical area:*"}
    else:
        q = {"get": "NAME", "for": "county:*"}
    if KEYS.get("census"):
        q["key"] = KEYS["census"]
    url = f"https://api.census.gov/data/{year}/acs/acs5?" + urllib.parse.urlencode(q, safe=":*,/", quote_via=urllib.parse.quote)
    body = cached(url, f"catalog_{kind}_{year}.json", 365)
    if not body:
        return []
    rows = json.loads(body)
    out = []
    for r in rows[1:]:
        if kind == "cbsa":
            out.append((r[1], r[0]))
        else:
            out.append((r[1] + r[2], r[0]))
    return out


def parse_state(s):
    s = s.strip().rstrip(".")
    if s.upper() in STATES:
        return s.upper()
    return NAME_TO_ABBR.get(s.lower())


def resolve(text, cbsas, counties):
    t = text.strip()
    m = re.match(r"^(cbsa|county)\s*:\s*(\d{5})$", t, re.I)
    if m:
        kind, code = m.group(1).lower(), m.group(2)
        pool = cbsas if kind == "cbsa" else counties
        for c, n in pool:
            if c == code:
                return make_geo(kind, c, n, t)
        raise ValueError(f"No {kind} with code {code}")
    if t.lower() in ("us", "usa", "united states"):
        return Geo("United States", "us", "00000", [], t)

    place, state = t, None
    if "," in t:
        place, st = t.rsplit(",", 1)
        state = parse_state(st)
    place_l = place.strip().lower()
    wants_county = bool(re.search(r"\b(county|parish|borough)\b", place_l)) or place_l.endswith(" city")

    def cbsa_score(name):
        cities, _, sts = name.partition(",")
        sts = sts.replace("Metro Area", "").replace("Micro Area", "").strip()
        if state and state not in sts.split("-"):
            return 0
        parts = [c.strip().lower() for c in re.split(r"[-/]", cities)]
        if place_l in parts:
            return 1.0 + (0.1 if "Metro" in name else 0) + (0.05 if parts[0] == place_l else 0)
        best = max(difflib.SequenceMatcher(None, place_l, p).ratio() for p in parts)
        return best + (0.05 if "Metro" in name else 0)

    def county_score(name):
        cname, _, sname = name.partition(",")
        if state and NAME_TO_ABBR.get(sname.strip().lower()) != state:
            return 0
        base = re.sub(r"\b(county|parish|borough)\b", "", place_l).strip()
        cl = cname.lower()
        if place_l == cl or (not place_l.endswith(" city") and base + " county" == cl):
            return 1.1
        return difflib.SequenceMatcher(None, place_l, cl).ratio()

    if not wants_county:
        ranked = sorted(cbsas, key=lambda cn: cbsa_score(cn[1]), reverse=True)
        if ranked and cbsa_score(ranked[0][1]) >= 0.85:
            c, n = ranked[0]
            return make_geo("cbsa", c, n, t)
    ranked = sorted(counties, key=lambda cn: county_score(cn[1]), reverse=True)
    if ranked and county_score(ranked[0][1]) >= 0.85:
        c, n = ranked[0]
        return make_geo("county", c, n, t)
    sugg = [n for _, n in sorted(cbsas, key=lambda cn: cbsa_score(cn[1]), reverse=True)[:3]]
    sugg += [n for _, n in ranked[:3]]
    raise ValueError(f'Could not match "{t}". Closest: ' + "; ".join(sugg) +
                     '. Try "City, ST" for a metro, "Name County, ST" for a county, or cbsa:XXXXX / county:XXXXX.')


def make_geo(kind, code, name, typed):
    if kind == "cbsa":
        sts = name.partition(",")[2].replace("Metro Area", "").replace("Micro Area", "").strip().split("-")
        states = [STATES[s][0] for s in sts if s in STATES]
        return Geo(name, "cbsa", code, states, typed)
    return Geo(name, "county", code, [code[:2]], typed)


# --------------------------------------------------------------------------- ACS

class ACS:
    CORE = ["B01003_001E", "B11001_001E", "B19013_001E", "B01001_001E"] + \
           [f"B01001_{i:03d}E" for i in list(range(20, 26)) + list(range(44, 50))]
    EXTRA = ["B01002_001E",
             "B23025_001E", "B23025_002E", "B08301_001E", "B08301_021E",
             "B25003_001E", "B25003_003E", "B25004_002E", "B25004_003E", "B25064_001E", "B25077_001E",
             "B14007_017E", "B14007_018E"]
    VARS = CORE + EXTRA

    def __init__(self):
        self.latest = None
        self.bad_vars = set()
        for y in range(THIS_YEAR - 1, THIS_YEAR - 4, -1):
            found = False
            for attempt in range(2):  # a single variable, so a renamed table can't hide a release
                status, body = http(self.url(y, "acs1", {"for": "us:1"}, ["B01003_001E"]))
                if status == 200 and body:
                    found = True
                    break
                time.sleep(3)
            if found:
                self.latest = y
                break
            log(f"ACS: {y} 1-year not available from the API (HTTP {status})")
        self.base = (self.latest - 5) if self.latest else None
        if self.base == 2020:  # no standard 2020 1-year release
            self.base = 2019
        log(f"ACS: latest 1-year release {self.latest}, compared with {self.base}")

    def url(self, year, survey, geo_q, variables=None):
        q = {"get": "NAME," + ",".join(variables or self.VARS)}
        q.update(geo_q)
        if KEYS.get("census"):
            q["key"] = KEYS["census"]
        return f"https://api.census.gov/data/{year}/acs/{survey}?" + urllib.parse.urlencode(q, safe=":*,/", quote_via=urllib.parse.quote)

    @staticmethod
    def geo_q(geo):
        if geo.level == "cbsa":
            return {"for": f"metropolitan statistical area/micropolitan statistical area:{geo.code}"}
        if geo.level == "county":
            return {"for": f"county:{geo.code[2:]}", "in": f"state:{geo.code[:2]}"}
        if geo.level == "place":
            return {"for": f"place:{geo.code[2:]}", "in": f"state:{geo.code[:2]}"}
        if geo.level == "zcta":
            return {"for": f"zip code tabulation area:{geo.code}"}
        return {"for": "us:1"}

    @staticmethod
    def clean(v):
        n = num(v)
        return None if n is None or n < -100000000 else n  # Census marks missing values with -666666666 etc.

    def fetch(self, geo, year, survey, variables):
        u = self.url(year, survey, self.geo_q(geo), variables)
        status, body = http(u)
        if status != 200 or not body:
            return None, u, status
        rows = json.loads(body)
        return dict(zip(rows[0], rows[1])), u, status

    def get(self, geo, year):
        rec = u = survey = None
        for survey in ((self.force,) if getattr(self, "force", None) else ("acs1", "acs5")):
            rec, u, _ = self.fetch(geo, year, survey, self.CORE)
            if rec and (self.clean(rec.get("B19013_001E")) or 0) > 0:
                break
            rec = None
        if not rec:
            return None, None, None
        extra, _, status = self.fetch(geo, year, survey, self.EXTRA)
        if extra is None:  # one variable not in this year's release: ask one at a time, skip the bad ones
            extra = {}
            for v in self.EXTRA:
                r1, _, st = self.fetch(geo, year, survey, [v])
                if r1:
                    extra[v] = r1.get(v)
                elif (year, v) not in self.bad_vars:
                    self.bad_vars.add((year, v))
                    log(f"ACS {year}: variable {v} not available (HTTP {st})")
        rec.update({k: v for k, v in extra.items() if k in self.EXTRA})
        gaps = [v for v in self.VARS if self.clean(rec.get(v)) is None]
        if gaps and survey == "acs1":  # small areas: the 1-year survey leaves some cells blank
            for y5 in (year, year - 1):  # the newest 5-year release can come out after the 1-year one
                r5, _, _ = self.fetch(geo, y5, "acs5", gaps)
                if not r5:
                    continue
                filled = [v for v in gaps if self.clean(r5.get(v)) is not None]
                rec.update({v: r5[v] for v in filled})
                if filled:
                    log(f"{geo.label}: ACS {year} 1-year has no {', '.join(filled)}; used the {y5 - 4}-{y5} 5-year survey for those")
                gaps = [v for v in gaps if v not in filled]
                if not gaps:
                    break
            if gaps:
                log(f"{geo.label}: ACS {year} has no {', '.join(gaps)} in the 1-year or 5-year survey")
        for k in list(rec):
            if k in self.VARS:
                rec[k] = self.clean(rec[k])
        return rec, survey, u

    EDU = [  # (label, numerator vars, denominator var, dataset path suffix)
        ("B15003", ["B15003_022E", "B15003_023E", "B15003_024E", "B15003_025E"], "B15003_001E", ""),
        ("B06009", ["B06009_005E", "B06009_006E"], "B06009_001E", ""),
        ("S1501", ["S1501_C02_015E"], None, "/subject"),
    ]

    def education(self, geo, year, prefer=None):
        """Bachelor's-degree share of adults 25+, from the first table that answers for this year
        (the table named in prefer first, so a change over time compares the same table)."""
        order = sorted(self.EDU, key=lambda e: e[0] != prefer)
        for label, nums_, den, sub in order:
            for survey in ((self.force,) if getattr(self, "force", None) else ("acs1", "acs5")):
                vars_ = nums_ + ([den] if den else [])
                u = self.url(year, survey + sub if sub else survey, self.geo_q(geo), vars_)
                status, body = http(u)
                if status != 200 or not body:
                    continue
                rows = json.loads(body)
                rec = dict(zip(rows[0], rows[1]))
                vals = [self.clean(rec.get(v)) for v in nums_]
                if None in vals:
                    continue
                if den:
                    d = self.clean(rec.get(den))
                    if not d:
                        continue
                    return sum(vals) / d * 100, f"{label}, {survey}", u
                return vals[0], f"{label}, {survey}", u
        return None, None, None

    def same_area(self, geo, base):
        """Whether the base-year record covers today's metro; the national build checks county populations."""
        return True

    def metrics(self, geo, add, cpi):
        if not self.latest:
            return
        yr = self.latest
        now, s_now, u_now = self.get(geo, yr)
        if not now:  # under 65,000 people: no 1-year survey, and the newest 5-year survey may not be out yet
            yr = self.latest - 1
            now, s_now, u_now = self.get(geo, yr)
        if not now:
            log(f"{geo.name}: no ACS data")
            return
        base, s_base, u_base = self.get(geo, self.base)
        if base and s_base != s_now:  # never compare a 1-year survey with a 5-year one: use the same survey for both
            keep = getattr(self, "force", None)
            self.force = s_now
            base, s_base, u_base = self.get(geo, self.base)
            self.force = keep
            if base and s_base != s_now:
                base = None
        if base and geo.level == "cbsa" and not self.same_area(geo, base):
            log(f"{getattr(geo, 'label', geo.name)}: the metro's official boundary changed since {self.base}, so ACS "
                f"{self.base}-{yr} changes are left out (they would compare different areas)")
            base = None
        lab = lambda s, y: f"{y} ACS 1-year" if s == "acs1" else f"{y - 4}-{y} ACS 5-year"
        hh = num(now["B11001_001E"])
        add("households_k", hh / 1000 if hh else None, lab(s_now, yr), u_now)
        inc = num(now["B19013_001E"])
        add("med_hhi", inc, lab(s_now, yr), u_now)
        tot = num(now["B01001_001E"])
        old = sum(num(now[f"B01001_{i:03d}E"]) or 0 for i in list(range(20, 26)) + list(range(44, 50)))
        add("age65_share", old / tot * 100 if tot else None, lab(s_now, yr), u_now)
        L = lab(s_now, yr)
        f = lambda rec, v: num(rec.get(v))
        def ratio(rec, nums, den):
            d = f(rec, den)
            n = [f(rec, v) for v in nums]
            return sum(n) / d * 100 if d and None not in n else None
        keep = getattr(self, "force", None)
        self.force = s_now  # the degree share comes from the same survey as everything else on the page
        ba, ba_src, ba_url = self.education(geo, yr)
        self.force = keep
        add("ba_share", ba, f"{L} ({ba_src.split(',')[0]})" if ba_src else L, ba_url or u_now)
        add("median_age", f(now, "B01002_001E"), L, u_now)
        add("college_share", ratio(now, ["B14007_017E", "B14007_018E"], "B01003_001E"), L, u_now)
        add("lfpr", ratio(now, ["B23025_002E"], "B23025_001E"), L, u_now)
        add("wfh_share", ratio(now, ["B08301_021E"], "B08301_001E"), L, u_now)
        add("renter_share", ratio(now, ["B25003_003E"], "B25003_001E"), L, u_now)
        renters, for_rent, rented_vac = f(now, "B25003_003E"), f(now, "B25004_002E"), f(now, "B25004_003E")
        if renters and for_rent is not None and rented_vac is not None:
            add("rental_vacancy", for_rent / (renters + for_rent + rented_vac) * 100, L, u_now)
        rent, value = f(now, "B25064_001E"), f(now, "B25077_001E")
        add("median_rent", rent, L, u_now)
        add("home_value", value, L, u_now)
        if rent and inc:
            add("rent_to_income", rent * 12 / inc * 100, L, u_now)
        geo.acs_pop = (yr, f(now, "B01003_001E"))
        if base:
            span = f"{lab(s_base, self.base)} to {lab(s_now, yr)}"
            pop1, pop0 = f(now, "B01003_001E"), f(base, "B01003_001E")
            # a jump over 30% between surveys usually means a redrawn boundary (places were redrawn for 2020)
            if pop1 and pop0 and (geo.level not in ("place", "zcta") or abs(pop1 / pop0 - 1) <= 0.30):
                add("pop_g5_acs", pct(pop1, pop0), span, u_now + " | " + u_base)
            tot0 = num(base.get("B01001_001E"))
            old0 = sum(num(base.get(f"B01001_{i:03d}E")) or 0 for i in list(range(20, 26)) + list(range(44, 50)))
            if old and old0:
                add("age65_g5", pct(old, old0), span, u_now + " | " + u_base)
            hh0 = num(base["B11001_001E"])
            add("hh_g5", pct(hh, hh0), span, u_now + " | " + u_base)
            geo.hh_added = (hh - hh0) if hh and hh0 else None
            inc0 = num(base["B19013_001E"])
            c1, c0 = cpi.get(yr), cpi.get(self.base)
            if inc and inc0 and c1 and c0:
                add("inc_g5_real", pct(inc / c1, inc0 / c0), f"{span}, adjusted with CPI-U", u_now + " | " + u_base)
            rent0 = num(base.get("B25064_001E"))
            if rent and rent0 and c1 and c0:
                add("rent_g5_real", pct(rent / c1, rent0 / c0), f"{span}, adjusted with CPI-U", u_now + " | " + u_base)
            self.force = s_now
            ba0, ba0_src, ba0_url = self.education(geo, self.base, prefer=(ba_src or "").split(",")[0])
            self.force = keep
            if ba is not None and ba0 is not None:
                note = "" if (ba_src or "").split(",")[0] == (ba0_src or "").split(",")[0] else f" ({ba0_src} vs {ba_src})"
                add("ba_share_chg", ba - ba0, f"{span}{note}", (ba_url or "") + " | " + (ba0_url or ""))


# --------------------------------------------------------------------------- BLS API (CES, LAUS, CPI)

def bls_series(ids, start, end):
    """Returns {series_id: [(year, period, value), ...]}.
    The BLS API allows 500 requests a day per key and a national build needs about 90, so every answer is saved in
    cache/bls/. A saved answer under 20 hours old is reused without asking BLS again (same-day rebuilds cost nothing),
    and when BLS refuses (daily limit reached, outage) the last saved answer is used, so numbers never drop out."""
    out = {}
    url = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
    folder = CACHE / "bls"
    folder.mkdir(parents=True, exist_ok=True)
    stats = {"api": 0, "fresh": 0, "fallback": 0, "missing": 0, "rate_limited": 0}
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        key = hashlib.sha1(json.dumps([chunk, start, end]).encode()).hexdigest()[:20]
        p = folder / f"{key}.json"
        d = None
        if p.exists() and time.time() - p.stat().st_mtime < 20 * 3600:
            d = json.loads(p.read_text())
            stats["fresh"] += 1
        else:
            payload = {"seriesid": chunk, "startyear": str(start), "endyear": str(end), "annualaverage": True}
            if KEYS.get("bls"):
                payload["registrationkey"] = KEYS["bls"]
            try:
                status, body = http(url, data=json.dumps(payload).encode(), headers={"Content-type": "application/json"})
                got = json.loads(body or b"{}")
            except (RuntimeError, ValueError) as e:
                got = {"status": "ERROR", "message": [str(e)]}
            if got.get("status") == "REQUEST_SUCCEEDED" and got.get("Results", {}).get("series"):
                d = got
                p.write_text(json.dumps(got))
                stats["api"] += 1
            else:
                msg = "; ".join(got.get("message", []) or [str(got.get("status"))])
                if re.search(r"threshold|daily|limit|429", msg, re.I):
                    stats["rate_limited"] += 1
                if stats["fallback"] + stats["missing"] == 0:
                    log("BLS API refused a request: " + redact(msg))
                if p.exists():
                    d = json.loads(p.read_text())
                    stats["fallback"] += 1
                else:
                    stats["missing"] += 1
        for s in (d or {}).get("Results", {}).get("series", []):
            pts = [(int(x["year"]), x["period"], num(x["value"])) for x in s.get("data", []) if num(x["value"]) is not None]
            if pts:
                out[s["seriesID"]] = pts
    log(f"BLS API: {stats['api']} requests answered, {stats['fresh']} reused from today's saved copy, "
        f"{stats['fallback']} filled from an older saved copy, {stats['missing']} with no data")
    bls_series.stats = stats
    return out


def bls_url(sid):
    return f"https://data.bls.gov/timeseries/{sid}"


def annual(pts):
    return {y: v for y, p, v in pts if p == "M13"}


def latest_month(pts, cap=None):
    m = [(y, int(p[1:]), v) for y, p, v in pts if p.startswith("M") and p != "M13"]
    if cap:
        m = [x for x in m if (x[0], x[1]) <= cap]
    if not m:
        return None, None
    m.sort()
    y, mo, v = m[-1]
    have = {(yy, mm): vv for yy, mm, vv in m}
    latest_month.prior_mo = mo
    return (y, mo, v), have.get((y - 1, mo))  # the same month a year earlier, or None (never a neighbouring month)


def monthly(pts, last_n=120):
    """[(\"YYYY-MM\", value)] for the newest last_n months, for trend lines."""
    m = sorted((y, int(p[1:]), v) for y, p, v in pts if p.startswith("M") and p != "M13")
    return [(f"{y}-{mo:02d}", v) for y, mo, v in m[-last_n:]]


def yoy_pair(pts, cap=None, back=0):
    """The latest month that has the same month a year earlier (and, with back=1, two years earlier too):
    (year, month, value, value a year earlier, value two years earlier). A 12-month change always compares the
    same calendar month; if that month is missing (e.g. October 2025, not surveyed during the federal shutdown),
    the change steps back to the latest month that has both, and its label says which months."""
    m = [(y, int(p[1:]), v) for y, p, v in pts if p.startswith("M") and p != "M13"]
    if cap:
        m = [x for x in m if (x[0], x[1]) <= cap]
    have = {(y, mo): v for y, mo, v in m}
    for y, mo, v in sorted(m, reverse=True)[:14]:
        a = have.get((y - 1, mo))
        b = have.get((y - 2, mo))
        if a is not None and (not back or b is not None):
            return y, mo, v, a, b
    return None


def ces_ids(geo):
    if geo.level == "us":
        return ["CEU0000000001"]
    if geo.level == "cbsa":
        return [f"SMU{st}{geo.code}0000000001" for st in geo.states]
    return []


def laus_id(geo):
    if geo.level == "us":
        return "LNU04000000"
    if geo.level == "cbsa":
        return f"LAUMT{geo.states[0]}{geo.code}00000003" if geo.states else None
    return f"LAUCN{geo.code}0000000003"


def laus_ids(geo):
    if geo.level == "cbsa":
        return [f"LAUMT{st}{geo.code}00000003" for st in geo.states]
    i = laus_id(geo)
    return [i] if i else []


MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def bls_metrics(geo, add, data, employment_rows):
    # CES total nonfarm
    ces = next((data[s] for s in ces_ids(geo) if s in data), None)
    sid = next((s for s in ces_ids(geo) if s in data), None)
    cap = bls_metrics.cap.get("ces") if geo.level == "us" else None
    if ces and latest_month(ces, cap)[0]:
        (y, mo, v), _ = latest_month(ces, cap)
        add("jobs_k", v, f"{MONTHS[mo - 1]} {y} (not seasonally adjusted)", bls_url(sid))
        pr = yoy_pair(ces, cap)
        if pr and (pr[0], pr[1]) != (y, mo):
            pr = None  # never pair a change with a different month than the job count shown
        if pr:
            y1, m1, v1, a1, _ = pr
            add("job_g1", pct(v1, a1), f"{MONTHS[m1 - 1]} {y1 - 1} to {MONTHS[m1 - 1]} {y1} (BLS monthly survey)", bls_url(sid))
        pr = yoy_pair(ces, cap, back=1)
        if pr:
            y1, m1, v1, a1, b1 = pr
            g1, g0 = pct(v1, a1), pct(a1, b1)
            add("job_g1_prior", g0, f"{MONTHS[m1 - 1]} {y1 - 2} to {MONTHS[m1 - 1]} {y1 - 1} (BLS monthly survey)", bls_url(sid))
            add("job_accel", g1 - g0, f"{MONTHS[m1 - 1]} {y1 - 1} to {MONTHS[m1 - 1]} {y1} vs the 12 months before (BLS monthly survey)", bls_url(sid))
        a = annual(ces)
        full = [yy for yy in a if yy >= 2019]
        if 2019 in a and full:
            last = max(full)
            add("job_g5", pct(a[last], a[2019]), f"2019-{last} annual averages", bls_url(sid))
            add("job_cagr", cagr(a[last], a[2019], last - 2019), f"2019-{last} annual averages", bls_url(sid))
            if last - 10 in a:
                add("job_g10", pct(a[last], a[last - 10]), f"{last - 10}-{last} annual averages", bls_url(sid))
            ts_add(geo, "Nonfarm jobs (thousands), annual average", sorted(a.items()), "BLS CES")
            geo.ces_annual = a
            for yy in sorted(full):
                employment_rows.append({"market": geo.label, "year": yy, "jobs_index": round(a[yy] / a[2019] * 100, 1)})
    elif geo.level == "cbsa":
        log(f"{geo.name}: no BLS metro jobs series found (tried {', '.join(ces_ids(geo))})")

    if geo.level == "us" and data.get("CUUR0000SA0"):
        pr = yoy_pair(data["CUUR0000SA0"])
        if pr:
            y, mo, v, prior, _ = pr
            add("cpi_g1", pct(v, prior), f"{MONTHS[mo - 1]} {y - 1} to {MONTHS[mo - 1]} {y}", bls_url("CUUR0000SA0"))

    lid = next((s for s in laus_ids(geo) if s in data), None)
    cap = bls_metrics.cap.get("laus") if geo.level == "us" else None
    if lid and latest_month(data[lid], cap)[0]:
        (y, mo, v), prior = latest_month(data[lid], cap)
        gap = "" if prior is not None else f"; no 12-month change: {MONTHS[mo - 1]} {y - 1} was never published (federal shutdown)"
        add("unemp", v, f"{MONTHS[mo - 1]} {y} (not seasonally adjusted){gap}", bls_url(lid))
        ts_add(geo, "Unemployment rate, annual average", sorted(annual(data[lid]).items()), "BLS LAUS")
        if prior is not None:  # the change always ends in the same month as the rate shown next to it
            add("unemp_chg", v - prior, f"{MONTHS[mo - 1]} {y - 1} to {MONTHS[mo - 1]} {y}", bls_url(lid))
    else:
        log(f"{geo.name}: no unemployment series found (tried {', '.join(laus_ids(geo))})")


# --------------------------------------------------------------------------- QCEW

# Each group lists industry definitions in order of preference. BLS hides ("suppresses") an industry
# where it would expose a single large employer; a hidden industry counts as zero and makes growth
# look like a collapse. So each group uses the first definition with nothing hidden in either year.
# The broad definitions come first because BLS hides them far less often, which keeps markets comparable.
OFFICE_SETS = [("information, financial activities, professional and business services", ["1022", "1023", "1024"]),
               ("NAICS 51-56", ["51", "52", "53", "54", "55", "56"]),
               ("financial activities and professional and business services (information excluded: BLS hides it here)", ["1023", "1024"])]
RETAIL_SETS = [("NAICS 44-45 retail trade", ["44-45"])]
INDUSTRIAL_SETS = [("NAICS 31-33, 42, 48-49 manufacturing, wholesale, transportation and warehousing", ["31-33", "42", "48-49"]),
                   ("manufacturing plus trade, transportation and utilities, minus retail", ["1013", "1021", "-44-45"]),
                   ("manufacturing supersector plus NAICS 42 and 48-49", ["1013", "42", "48-49"])]
LEISURE_SETS = [("leisure and hospitality supersector", ["1026"]), ("NAICS 71-72", ["71", "72"])]
HEALTH_SETS = [("NAICS 62 health care and social assistance", ["62"]),
               ("NAICS 621-622 ambulatory care and hospitals", ["621", "622"])]


SUPERSECTORS = {"1011": "natural resources and mining", "1012": "construction", "1013": "manufacturing",
                "1021": "trade, transportation and utilities", "1022": "information", "1023": "financial activities",
                "1024": "professional and business services", "1025": "education and health services",
                "1026": "leisure and hospitality", "1027": "other services"}


def qcew_area(geo):
    if geo.level == "us":
        return "US000"
    if geo.level == "cbsa":
        return "C" + geo.code[:4]
    return geo.code


def qcew_year(area, year):
    url = f"https://data.bls.gov/cew/data/api/{year}/a/area/{area}.csv"
    body = cached(url, f"qcew_{year}_{area}.csv", 90 if year >= THIS_YEAR - 2 else 3650)
    if not body:
        return None, url
    return list(csv.DictReader(io.StringIO(body.decode("utf-8", "replace")))), url


def qcew_sums(rows):
    s = {"total": None, "private": None, "pay": None, "estabs": None, "federal": None, "ind": {}, "hidden": set()}
    for r in rows:
        own, ind = r.get("own_code"), r.get("industry_code")
        e = num(r.get("annual_avg_emplvl"))
        if own == "0" and ind == "10":
            s["total"] = e
            s["pay"] = num(r.get("avg_annual_pay"))
        if own == "1" and ind == "10":
            s["federal"] = e
        if own == "5":
            if ind == "10":
                s["private"] = e
                s["estabs"] = num(r.get("annual_avg_estabs"))
            s["ind"][ind] = e
            if (r.get("disclosure_code") or "").strip() == "N":
                s["hidden"].add(ind)
    return s


MIN_COVER = 0.95  # share of jobs that must be disclosed in every compared year before a figure is shown


def group_total(d, codes):
    """Jobs in an industry group; a code starting with '-' is subtracted (e.g. a supersector minus retail)."""
    return sum((-1 if c.startswith("-") else 1) * (d["ind"][c.lstrip("-")] or 0) for c in codes)


def group_clean(d, codes):
    """True when every industry in the group is published (not hidden) in this file."""
    return bool(d and d.get("private")) and all(c.lstrip("-") in d["ind"] and c.lstrip("-") not in d["hidden"] for c in codes)


def qcew_group(now, base, sets):
    """Single-area form kept for callers that compare two files directly: first definition with nothing hidden
    in either year, otherwise nothing (never a subset of the group). Returns (label, now, base, note)."""
    for label, codes in sets:
        if group_clean(now, codes) and (base is None or group_clean(base, codes)):
            return label, group_total(now, codes), (group_total(base, codes) if base else None), None
    return sets[0][0], None, None, "suppressed"


_SUMS = {}


def unit_sums(area, year):
    key = (area, year)
    if key not in _SUMS:
        rows, url = qcew_year(area, year)
        _SUMS[key] = (qcew_sums(rows) if rows else None, url)
    return _SUMS[key]


def qcew_units(geo, area, years):
    """Ways to measure this place in every one of `years`, each a list (one per year) of {unit: sums}, with the same
    units in every year. A metro is tried first as its own BLS file (only when that file has industry detail and
    today's boundary in every year), then as the sum of today's counties: the same county set in every year."""
    out = []
    own = []
    for y in years:
        d, _ = unit_sums(area, y)
        if not d or not d.get("private"):
            break
        if geo.level == "cbsa" and qcew_boundary_fix(geo, area, y, d) is not d:
            break
        own.append({area: d})
    if len(own) == len(years):
        out.append(("file", own))
    if geo.level == "cbsa" and getattr(geo, "counties", None):
        out.append(("counties", [{c: unit_sums(c, y)[0] for c in geo.counties} for y in years]))
    return out


QCEW_CHECK = {"groups": 0, "inconsistent": 0}


def qcew_group_units(geo, area, years, sets):
    """One industry group across `years`, counting only cells disclosed in every year.
    Returns dict(label, values, private, cover, dropped, n_units) where values is None when
    less than MIN_COVER of the place's jobs can be compared (too much hidden by BLS)."""
    best = None
    for kind, maps in qcew_units(geo, area, years):
        units = list(maps[0])
        weight = {u: (maps[-1 if len(maps) > 1 else 0].get(u) or {}).get("total") for u in units}
        if any(not w for w in weight.values()):  # a county file is missing: can't tell how much is left out
            continue
        allw = sum(weight.values())
        for label, codes in sets:
            ok = [u for u in units if all(group_clean(m.get(u), codes) for m in maps)]
            cover = sum(weight[u] for u in ok) / allw if allw else 0
            if best is None or cover > best["cover"] + 1e-9:
                best = {"label": label, "codes": codes, "cover": cover, "ok": ok, "maps": maps,
                        "dropped": [u for u in units if u not in ok], "n_units": len(units), "kind": kind}
            if cover >= 0.9999:
                break
        if best and best["cover"] >= 0.9999:
            break
    if not best:
        return None
    # Consistency guard (reported in build_health.json): a year-over-year figure must compare the same units (the
    # metro file, or the same set of today's counties) in every year, and every unit counted must be present in each.
    QCEW_CHECK["groups"] += 1
    keys = [set(m) for m in best["maps"]]
    if any(k != keys[0] for k in keys) or any(not m.get(u) for m in best["maps"] for u in best["ok"]):
        QCEW_CHECK["inconsistent"] += 1
        log(f"{getattr(geo, 'label', area)}: QCEW comparison skipped: the counties differ between years")
        best["values"] = best["private"] = None
        best["cover"] = 0
        return best
    if best["cover"] < MIN_COVER:
        best["values"] = best["private"] = None
        return best
    best["values"] = [sum(group_total(m[u], best["codes"]) for u in best["ok"]) for m in best["maps"]]
    best["private"] = [sum(m[u]["private"] for u in best["ok"]) for m in best["maps"]]
    return best


def suppressed_note(r):
    return (f"Not reliable (suppressed data): BLS hides part of this industry group, so only {r['cover']:.0%} of jobs "
            f"could be compared on one definition in every year (needs {MIN_COVER:.0%})")


def dropped_note(r):
    if not r["dropped"]:
        return ""
    return f"; excludes {len(r['dropped'])} of {r['n_units']} counties hidden by BLS ({1 - r['cover']:.0%} of jobs)"


def qcew_detail_year(geo):
    """Latest year whose QCEW file for this area has industry detail."""
    for y in range(THIS_YEAR - 1, THIS_YEAR - 4, -1):
        rows, _ = qcew_year(qcew_area(geo), y)
        if rows and qcew_sums(rows)["private"]:
            return y
    return None


def qcew_county_sums(counties, year):
    """qcew_sums for a group of counties, added up; an industry hidden in any county is hidden in the sum."""
    out = {"total": 0, "private": 0, "pay": None, "estabs": 0, "federal": 0, "ind": {}, "hidden": set()}
    wages = 0
    for c in counties:
        rows, _ = qcew_year(c, year)
        if not rows:
            return None
        d = qcew_sums(rows)
        for k in ("total", "private", "estabs", "federal"):
            out[k] = None if out[k] is None or d[k] is None else out[k] + d[k]
        if d["pay"] and d["total"]:
            wages += d["pay"] * d["total"]
        for ind, e in d["ind"].items():
            out["ind"][ind] = (out["ind"].get(ind) or 0) + (e or 0)
        out["hidden"] |= d["hidden"]
        for ind in list(out["ind"]):
            if ind not in d["ind"]:
                out["hidden"].add(ind)
    out["pay"] = wages / out["total"] if out["total"] else None
    return out


def qcew_boundary_fix(geo, area, year, sums):
    """BLS files each year's metro on that year's official boundary. When today's counties don't add up to the
    file's metro (the boundary changed, e.g. Salisbury MD-DE became Salisbury MD in 2023), use the counties."""
    if geo.level != "cbsa" or not getattr(geo, "counties", None) or not sums or not sums["total"]:
        return sums
    alt = qcew_county_sums(geo.counties, year)
    if alt and alt["total"] and abs(alt["total"] / sums["total"] - 1) > 0.02:
        if year not in getattr(geo, "_qcew_fixed", set()):
            geo._qcew_fixed = getattr(geo, "_qcew_fixed", set()) | {year}
            log(f"{getattr(geo, 'label', geo.name)}: QCEW {year} uses an older metro boundary; summed today's counties instead")
        return alt
    return sums


def qcew_metrics(geo, add):
    area = qcew_area(geo)
    latest = None
    for y in range(THIS_YEAR - 1, THIS_YEAR - 4, -1):
        rows, url = qcew_year(area, y)
        if rows:
            latest, rows_now, url_now = y, rows, url
            break
    if not latest:
        log(f"{geo.name}: no QCEW annual file for area {area}")
        return
    rows_base, url_base = qcew_year(area, 2019)
    now = qcew_sums(rows_now)
    pay_year, pay, pay_url = latest, now["pay"], url_now
    # total jobs use the newest annual file (BLS publishes totals before industry detail), so counts and growth are current
    tot_year, tot_url = latest, url_now
    tot = qcew_boundary_fix(geo, area, tot_year, now)

    def total_in(year):
        rows_t, url_t = qcew_year(area, year)
        if not rows_t:
            return None, url_t
        return qcew_boundary_fix(geo, area, year, qcew_sums(rows_t))["total"], url_t
    floor = getattr(qcew_metrics, "detail_year", None)
    if floor and floor < latest:  # every location and the US use the same year, so they compare
        rows_y, url_y = qcew_year(area, floor)
        if rows_y:
            latest, rows_now, url_now, now = floor, rows_y, url_y, qcew_sums(rows_y)
    if now["private"] is None and geo.level == "cbsa" and getattr(geo, "counties", None):
        # BLS publishes county industry detail before metro detail: add up the metro's counties for the same year
        alt = qcew_county_sums(geo.counties, latest)
        if alt and alt["private"]:
            now = alt
            qcew_metrics.summed = getattr(qcew_metrics, "summed", 0) + 1
    if now["private"] is None:  # newest metro files can hold only the all-industry total
        for y in range(latest - 1, latest - 3, -1):
            rows_y, url_y = qcew_year(area, y)
            if rows_y and qcew_sums(rows_y)["private"]:
                log(f"{geo.label}: QCEW {latest} has no industry detail yet; industry figures use {y}")
                latest, rows_now, url_now, now = y, rows_y, url_y, qcew_sums(rows_y)
                break
    base = qcew_boundary_fix(geo, area, 2019, qcew_sums(rows_base)) if rows_base else None
    now = qcew_boundary_fix(geo, area, latest, now)
    add("avg_pay", pay, f"{pay_year} annual", pay_url)
    if geo.level == "county":  # no CES series for counties: use QCEW for total jobs
        add("jobs_k", tot["total"] / 1000 if tot["total"] else None, f"{tot_year} annual average (QCEW covered jobs)", tot_url)
    if tot["total"]:
        t1, u1 = total_in(tot_year - 1)
        if t1:
            add("job_g1_annual", pct(tot["total"], t1), f"{tot_year - 1}-{tot_year} annual averages (QCEW)", tot_url + " | " + u1)
        if geo.level == "county":
            t5, u5 = total_in(2019)
            if t5:
                add("job_g5", pct(tot["total"], t5), f"2019-{tot_year} annual averages (QCEW)", tot_url + " | " + u5)
            t10, u10 = total_in(tot_year - 10)
            if t10:
                add("job_g10", pct(tot["total"], t10), f"{tot_year - 10}-{tot_year} annual averages (QCEW)", tot_url + " | " + u10)
    urls = url_now + (" | " + url_base if base else "")
    if base:
        add("estabs_g5", pct(now["estabs"], base["estabs"]), f"2019-{latest} annual", urls)
        c = getattr(qcew_metrics, "cpi", {})
        if pay and base["pay"] and c.get(pay_year) and c.get(2019):
            add("avg_pay_g5_real", pct(pay / c[pay_year], base["pay"] / c[2019]), f"2019-{pay_year}, adjusted with CPI-U", pay_url)
        geo.qcew_total = (pay_year, (qcew_sums(qcew_year(area, pay_year)[0] or [])["total"]))
    # Industry groups. A change compares only cells BLS discloses in BOTH years (same definition, same counties);
    # when under MIN_COVER of jobs can be compared, the figure is marked "not reliable (suppressed data)" instead.
    geo.suppressed = getattr(geo, "suppressed", {})

    def group_metric(metric, sets, years, value_fn, period_fn, url):
        r = qcew_group_units(geo, area, years, sets)
        if r is None:
            return None
        if r["values"] is None:
            geo.suppressed[metric] = suppressed_note(r)
            log(f"{geo.label}: QCEW {metric}: only {r['cover']:.0%} of jobs disclosed in {', '.join(map(str, years))}; marked not reliable")
            return r
        v = value_fn(r)
        if v is not None:
            add(metric, v, period_fn(r) + dropped_note(r) + ("" if r["kind"] != "counties" or geo.level != "cbsa" else "; summed from the metro's counties"), url)
        return r

    groups = (("office_jobs", OFFICE_SETS, "Office-using jobs"), ("health_jobs", HEALTH_SETS, "Healthcare jobs"),
              ("retail_jobs", RETAIL_SETS, "Retail jobs"), ("industrial_jobs", INDUSTRIAL_SETS, "Industrial jobs"),
              ("leisure_jobs", LEISURE_SETS, "Leisure and hospitality jobs"))
    changes = [(2019, "g5")] + [(latest - 1, "g1"), (latest - 10, "g10")]
    for key, sets, name in groups:
        for y0, suffix in changes:
            if suffix != "g5" and key not in ("office_jobs", "health_jobs"):
                continue
            if y0 >= latest or not qcew_year(area, y0)[0] and not getattr(geo, "counties", None):
                continue
            group_metric(f"{key}_{suffix}", sets, [latest, y0],
                         lambda r: pct(r["values"][0], r["values"][1]),
                         lambda r, y0=y0: f"{y0}-{latest} annual averages, {r['label']}", url_now)
        if key == "office_jobs":
            group_metric("office_jobs_share", sets, [latest], lambda r: r["values"][0] / r["private"][0] * 100,
                         lambda r: f"{latest} annual, {r['label']}", url_now)
            r = qcew_group_units(geo, area, [latest], sets)
            if r and r["values"] and not r["dropped"]:  # a count needs every county, or it would understate
                add("office_jobs_k", r["values"][0] / 1000, f"{latest} annual average, {r['label']}", url_now)
            elif r:
                geo.suppressed["office_jobs_k"] = suppressed_note(r) if r["values"] is None else \
                    "Not reliable (suppressed data): BLS hides this group in part of the area, so a count would be too low"
        # trend line 2019 to the newest year: one definition and one unit set across every year shown
        span = [y for y in range(2019, latest + 1)]
        r = qcew_group_units(geo, area, span, sets)
        if r and r["values"]:
            ts_add(geo, f"{name} (QCEW, thousands; {r['label']})", [(y, v / 1000) for y, v in zip(span, r["values"])], "BLS QCEW")
    if geo.level == "county":
        tl = [(y, total_in(y)[0]) for y in range(2019, tot_year + 1)]
        ts_add(geo, "Jobs (QCEW), annual average, thousands", [(y, v / 1000) for y, v in tl if v], "BLS QCEW")
    def sums_in(year):
        rows_y, _ = qcew_year(area, year)
        d = qcew_sums(rows_y) if rows_y else None
        if (d is None or d["private"] is None) and geo.level == "cbsa" and getattr(geo, "counties", None):
            d = qcew_county_sums(geo.counties, year)
        return qcew_boundary_fix(geo, area, year, d) if d else None
    per_year = {y: (now if y == latest else (base if y == 2019 else sums_in(y))) for y in range(2019, latest + 1)}
    pts = [(y, per_year[y]["estabs"]) for y in sorted(per_year) if per_year.get(y) and per_year[y].get("estabs")]
    if len(pts) >= 3:
        ts_add(geo, "Private establishments (QCEW)", pts, "BLS QCEW")

    # risk: federal government jobs and the most concentrated industry (location quotient vs the US)
    us_rows, us_url = qcew_year("US000", latest)
    us = qcew_sums(us_rows) if us_rows else None
    if now["federal"] is not None and now["total"]:
        add("fed_jobs_share", now["federal"] / now["total"] * 100, f"{latest} annual, federal government jobs / all jobs", url_now)
    if us and geo.level != "us" and now["private"] and us["private"]:
        best = None
        for code, name in SUPERSECTORS.items():
            e, E = now["ind"].get(code), us["ind"].get(code)
            if code in now["hidden"] or not e or not E:
                continue
            lq = (e / now["private"]) / (E / us["private"])
            if best is None or lq > best[0]:
                best = (lq, name, e / now["private"] * 100)
        if best:
            add("top_lq", best[0], f"{latest} annual: {best[1]} ({best[2]:.0f}% of private jobs)", url_now + " | " + us_url)
        if now["federal"] is not None and now["total"] and us["federal"] and us["total"]:
            add("fed_lq", (now["federal"] / now["total"]) / (us["federal"] / us["total"]), f"{latest} annual", url_now + " | " + us_url)


# --------------------------------------------------------------------------- Building permits

class Permits:
    def __init__(self):
        self.by_year = {}  # year -> {county_fips: units}
        self.urls = {}
        for y in range(THIS_YEAR - 1, THIS_YEAR - 8, -1):
            url = f"https://www2.census.gov/econ/bps/County/co{y}a.txt"
            body = cached(url, f"bps_co{y}a.txt", 90 if y >= THIS_YEAR - 2 else 3650)
            if not body:
                continue
            units = self.parse(body.decode("latin-1"))
            total = sum(v for k, v in units.items() if not k.startswith("mf:"))
            if not 500_000 <= total <= 3_000_000:
                log(f"Permits {y}: US total {total:,.0f} looks wrong; check the file layout ({url})")
                continue
            self.by_year[y] = units
            self.urls[y] = url
            if len(self.by_year) == 6:
                break
        if self.by_year:
            log(f"Building permits: county files for {min(self.by_year)}-{max(self.by_year)}")
        else:
            log("Building permits: no county files downloaded")

    @staticmethod
    def parse(text):
        units = {}
        for row in csv.reader(io.StringIO(text)):
            if len(row) < 17 or not row[0].strip().isdigit():
                continue
            st, co = row[1].strip().zfill(2), row[2].strip().zfill(3)
            vals = [num(row[i]) or 0 for i in (7, 10, 13, 16)]  # units in 1, 2, 3-4 and 5+ unit buildings
            units[st + co] = units.get(st + co, 0) + sum(vals)
            units["mf:" + st + co] = units.get("mf:" + st + co, 0) + vals[3]
        return units

    def units(self, geo, year, mf=False):
        d = self.by_year.get(year)
        if d is None:
            return None
        p = "mf:" if mf else ""
        if geo.level == "us":
            return sum(v for k, v in d.items() if k.startswith("mf:") == mf)
        if geo.level == "county":
            return d.get(p + geo.code, 0)
        return sum(d.get(p + c, 0) for c in geo.counties)

    def metrics(self, geo, add, acs):
        if not self.by_year:
            return
        if geo.level == "cbsa" and not geo.counties:
            log(f"{geo.name}: no county list, skipping permits")
            return
        last = max(self.by_year)
        yrs = [y for y in range(last - 4, last + 1) if y in self.by_year]
        tot = [self.units(geo, y) for y in yrs]
        urls = " | ".join(self.urls[y] for y in yrs)
        if geo.pop_now and tot:
            add("permits_per1k", sum(tot) / len(tot) / geo.pop_now * 1000, f"{yrs[0]}-{yrs[-1]} average", urls)
        now_u = self.units(geo, last)
        add("permits_units", now_u, f"{last}", self.urls[last])
        ts_add(geo, "Housing units permitted", [(y, self.units(geo, y)) for y in sorted(self.by_year)], "Census Building Permits Survey")
        if last - 1 in self.by_year:
            add("permits_g1", pct(now_u, self.units(geo, last - 1)), f"{last - 1}-{last}", self.urls[last])
        if last - 5 in self.by_year:
            add("permits_g5", pct(now_u, self.units(geo, last - 5)), f"{last - 5}-{last}", self.urls[last] + " | " + self.urls[last - 5])
        if now_u:
            add("permits_mf_share", self.units(geo, last, mf=True) / now_u * 100, f"{last}, units in buildings with 5+ units", self.urls[last])
        hh_added = getattr(geo, "hh_added", None)
        if acs.latest and hh_added and hh_added > 0:
            span = [y for y in range(acs.base + 1, acs.latest + 1) if y in self.by_year]
            if span:
                u = sum(self.units(geo, y) for y in span)
                add("permits_per_new_hh", u / hh_added, f"permits {span[0]}-{span[-1]} vs households added {acs.base}-{acs.latest}", urls)


# --------------------------------------------------------------------------- FRED (optional key)

def fred_obs(sid, start="2014-01-01"):
    if not KEYS.get("fred"):
        return None, None
    q = {"series_id": sid, "api_key": KEYS["fred"], "file_type": "json", "observation_start": start}
    url = "https://api.stlouisfed.org/fred/series/observations?" + urllib.parse.urlencode(q)
    status, body = http(url)
    if status != 200 or not body:
        return None, f"https://fred.stlouisfed.org/series/{sid}"
    obs = json.loads(body).get("observations", [])
    pts = [(o["date"], num(o["value"])) for o in obs if num(o.get("value")) is not None]
    return pts, f"https://fred.stlouisfed.org/series/{sid}"


def back(pts, months):
    """Value about `months` before the last point, and that point's date."""
    if not pts:
        return None, None
    last = dt.date.fromisoformat(pts[-1][0])
    target = (last.year * 12 + last.month - 1) - months
    ty, tm = divmod(target, 12)
    want = dt.date(ty, tm + 1, min(last.day, 28))  # same day of the month (matters for daily and weekly series)
    best = min(pts, key=lambda p: abs((dt.date.fromisoformat(p[0]) - want).days))
    if abs((dt.date.fromisoformat(best[0]) - want).days) > 20:  # same month only: never a neighbouring month
        return None, None
    return best[1], best[0]


def fred_metrics(geo, add):
    if not KEYS.get("fred"):
        return
    c = geo.code
    us = geo.level == "us"
    ids = {
        "hpi": "USSTHPI" if us else (f"ATNHPIUS{c}Q" if geo.level == "cbsa" else f"ATNHPIUS{c}A"),
        "list": "MEDLISPRIUS" if us else f"MEDLISPRI{c}",
        "inv": "ACTLISCOUUS" if us else f"ACTLISCOU{c}",
        "gdp": "GDPCA" if us else (f"QGMP{c}" if geo.level == "cbsa" else f"REALGDPALL{c}"),
        "rpp": None if us else (f"RPPSERVERENT{c}" if geo.level == "cbsa" else None),
        "rpp_all": f"RPPALL{c}" if geo.level == "cbsa" else None,
    }
    missing = []
    pts, url = fred_obs(ids["hpi"])
    if pts:
        step = 12 if ids["hpi"].endswith("A") else 3
        n_per_year = 12 // step
        a1, _ = back(pts, 12)
        a5, d5 = back(pts, 60)
        when = (lambda d: d[:4]) if step == 12 else (lambda d: f"{d[:4]} Q{(int(d[5:7]) - 1) // 3 + 1}")
        add("hpi_g1", pct(pts[-1][1], a1), f"{when(pts[-1][0])}, 1 year", url)
        add("hpi_cagr5", cagr(pts[-1][1], a5, 5), f"{when(d5) if d5 else ''} to {when(pts[-1][0])}", url)
        a10, d10 = back(pts, 120)
        if a10:
            add("hpi_g10", pct(pts[-1][1], a10), f"{when(d10)} to {when(pts[-1][0])}", url)
        ts_add(geo, "House price index (FHFA)", pts, "FHFA via FRED")
    else:
        missing.append(ids["hpi"])
    pts, url = fred_obs(ids["list"])
    if pts:
        a1, _ = back(pts, 12)
        add("list_price", pts[-1][1], pts[-1][0][:7], url)
        add("list_price_g1", pct(pts[-1][1], a1), f"{pts[-1][0][:7]}, 12 months", url)
        ts_add(geo, "Median listing price", pts, "Realtor.com via FRED")
    else:
        missing.append(ids["list"])
    pts, url = fred_obs(ids["inv"])
    if pts:
        a1, _ = back(pts, 12)
        add("inventory_g1", pct(pts[-1][1], a1), f"{pts[-1][0][:7]}, 12 months", url)
    else:
        missing.append(ids["inv"])
    pts, url = fred_obs(ids["gdp"], "2010-01-01")
    if pts:
        a5, d5 = back(pts, 60)
        add("gdp_cagr5", cagr(pts[-1][1], a5, 5), f"{d5[:4] if d5 else ''}-{pts[-1][0][:4]}", url)
        ts_add(geo, "Real GDP (index or chained $)", pts, "BEA via FRED")
    else:
        missing.append(ids["gdp"])
    if ids["rpp"]:
        pts, url = fred_obs(ids["rpp"])
        if pts:
            add("rpp_housing", pts[-1][1], pts[-1][0][:4], url)
        else:
            missing.append(ids["rpp"])
    if ids["rpp_all"]:
        pts, url = fred_obs(ids["rpp_all"])
        if pts:
            add("rpp_all", pts[-1][1], pts[-1][0][:4], url)
        else:
            missing.append(ids["rpp_all"])
    if us:
        for sid, lvl, chg in (("MORTGAGE30US", "mortgage30", "mortgage30_chg"), ("DGS10", "treasury10", None)):
            pts, url = fred_obs(sid, f"{THIS_YEAR - 2}-01-01")
            if pts:
                add(lvl, pts[-1][1], pts[-1][0], url)
                a1, _ = back(pts, 12)
                if chg and a1 is not None:
                    add(chg, pts[-1][1] - a1, f"12 months to {pts[-1][0]}", url)
    missing = [m for m in missing if not re.match(r"^(QGMP|REALGDPALL)", m or "")]  # GDP comes from BEA in bulk
    if missing:
        log(f"{geo.label}: FRED has no series {', '.join(missing)}")


# --------------------------------------------------------------------------- HUD Fair Market Rents (optional token)

HUD_BASE = "https://www.huduser.gov/hudapi/public/fmr"
_hud_metros = None


def hud_get(path):
    url = f"{HUD_BASE}/{path}"
    status, body = http(url, headers={"Authorization": f"Bearer {KEYS['hud']}", "Accept": "application/json"})
    if status != 200 or not body:
        return None, url
    return json.loads(body), url


def hud_entity(geo):
    global _hud_metros
    if geo.level == "county":
        return f"{geo.code}99999"
    first = f"METRO{geo.code}M{geo.code}"
    d, _ = hud_get(f"data/{first}")
    if d:
        return first
    if _hud_metros is None:  # metro split into HUD sub-areas: take the one listed first for this CBSA
        lst, _ = hud_get("listMetroAreas")
        _hud_metros = lst if isinstance(lst, list) else []
    for m in _hud_metros:
        code = m.get("cbsa_code", "")
        if code.startswith(f"METRO{geo.code}"):
            log(f"{geo.label}: HUD splits this metro into rent areas; using {m.get('area_name', code)}")
            return code
    return None


def hud_fmr(entity, year=None):
    d, url = hud_get(f"data/{entity}" + (f"?year={year}" if year else ""))
    if not d:
        return None, None, url
    data = d.get("data", d)
    b = data.get("basicdata")
    if isinstance(b, list):
        b = next((x for x in b if str(x.get("zip_code", "")).lower() == "msa level"), b[0] if b else None)
    if not b:
        return None, None, url
    yr = num(data.get("year") or b.get("year"))
    return b, int(yr) if yr else None, url


def hud_metrics(geo, add):
    if not KEYS.get("hud") or geo.level == "us":
        return
    ent = hud_entity(geo)
    if not ent:
        log(f"{geo.label}: no HUD Fair Market Rent area found")
        return
    now, yr, url = hud_fmr(ent)
    if not now:
        log(f"{geo.label}: HUD Fair Market Rents returned nothing")
        return
    two, one = num(now.get("Two-Bedroom")), num(now.get("One-Bedroom"))
    add("fmr_2br", two, f"FY{yr}", url)
    add("fmr_1br", one, f"FY{yr}", url)
    hist = [(yr, two)]
    if yr:
        for back_yrs in (1, 5):
            old, _, url_old = hud_fmr(ent, yr - back_yrs)
            o2 = num(old.get("Two-Bedroom")) if old else None
            hist.append((yr - back_yrs, o2))
            if back_yrs == 1:
                add("fmr_g1", pct(two, o2), f"FY{yr - 1} to FY{yr}", url)
            else:
                add("fmr_cagr5", cagr(two, o2, 5), f"FY{yr - 5} to FY{yr}", url)
    ts_add(geo, "HUD Fair Market Rent, 2-bedroom", sorted(hist), "HUD")


# --------------------------------------------------------------------------- BEA (optional)

_bea_bulk = {}


def bea_call(table, line, geofips, years):
    q = {"UserID": KEYS["bea"], "method": "GetData", "datasetname": "Regional", "TableName": table,
         "LineCode": line, "GeoFips": geofips, "Year": years, "ResultFormat": "json"}
    url = "https://apps.bea.gov/api/data/?" + urllib.parse.urlencode(q)
    time.sleep(0.8)  # BEA allows about 100 requests a minute
    status, body = http(url, timeout=180)
    try:
        res = json.loads(body)["BEAAPI"]
    except Exception:
        return None, url, f"HTTP {status}"
    r = res.get("Results", {})
    if isinstance(r, list):
        r = r[0] if r else {}
    err = r.get("Error") or res.get("Error")
    if err:
        if isinstance(err, list):
            err = err[0]
        msg = err.get("APIErrorDescription") or err.get("ErrorDetail", {}).get("Description") or str(err)
        return None, url, msg
    return r.get("Data") or [], url, None


def bea_values(table, line, geofips, years):
    """{geofips: {year: value}} from one GetData call (geofips may be a comma list), plus URL and error."""
    data, url, err = bea_call(table, line, geofips, years)
    out = {}
    for d in data or []:
        v = num(d.get("DataValue"))
        if v is not None:
            out.setdefault(d.get("GeoFips"), {})[int(d["TimePeriod"])] = v
    return out, url, err


def bea_table(geo, table, line):
    """{year: value} for one BEA regional table line (CAINC1 and CAGDP9 cover counties and metros), and the URL.
    For a metro it asks for the metro first; if BEA refuses, it adds up the metro's counties."""
    fips = "00000" if geo.level == "us" else geo.code
    years = ",".join(str(y) for y in range(THIS_YEAR - 12, THIS_YEAR))
    errors = []
    for yrs in (years, "LAST5"):
        vals, url, err = bea_values(table, line, fips, yrs)
        if vals.get(fips):
            return vals[fips], url, None
        errors.append(err or "no rows")
    if geo.level == "cbsa" and geo.counties:
        vals, url, err = bea_values(table, line, ",".join(geo.counties), years)
        if vals:
            yrs_all = set.intersection(*(set(v) for v in vals.values()))
            if len(vals) == len(geo.counties) and yrs_all:
                return {y: sum(vals[c][y] for c in vals) for y in yrs_all}, url, "summed from the metro's counties"
            errors.append(f"county sum incomplete ({len(vals)} of {len(geo.counties)} counties)")
        else:
            errors.append(err or "no county rows")
    log(f"{geo.label}: BEA {table} line {line} returned no data (BEA says: {'; '.join(dict.fromkeys(errors))})")
    return {}, None, None


def bea_metrics(geo, add):
    if not KEYS.get("bea"):
        return
    if geo.level == "cbsa":
        # per-capita income is a ratio, so a county sum needs income (line 1) and population (line 2)
        pcpi, url, note = bea_table(geo, "CAINC1", "3")
        if note:
            inc, url, _ = bea_table(geo, "CAINC1", "1")
            pop, _, _ = bea_table(geo, "CAINC1", "2")
            pcpi = {y: inc[y] * 1000 / pop[y] for y in inc if pop.get(y)}
    else:
        pcpi, url, note = bea_table(geo, "CAINC1", "3")
    if pcpi:
        last = max(pcpi)
        tag = f" ({note})" if note else ""
        add("pcpi", pcpi[last], f"{last}{tag}", url)
        if last - 5 in pcpi:
            add("pcpi_g5", pct(pcpi[last], pcpi[last - 5]), f"{last - 5}-{last}{tag}", url)
        if last - 10 in pcpi:
            add("pcpi_g10", pct(pcpi[last], pcpi[last - 10]), f"{last - 10}-{last}{tag}", url)
        c = getattr(bea_metrics, "cpi", {})
        if last - 5 in pcpi and c.get(last) and c.get(last - 5):
            add("pcpi_g5_real", pct(pcpi[last] / c[last], pcpi[last - 5] / c[last - 5]), f"{last - 5}-{last}, adjusted with CPI-U{tag}", url)
        ts_add(geo, "Per-capita personal income", sorted(pcpi.items()), "BEA")
    if geo.level != "us":
        gdp, url, note = bea_table(geo, "CAGDP9", "1")
        if gdp:
            last = max(gdp)
            tag = f" ({note})" if note else ""
            if last - 5 in gdp:
                add("gdp_cagr5", cagr(gdp[last], gdp[last - 5], 5), f"{last - 5}-{last}{tag}", url)  # replaces FRED's
            ts_add(geo, "Real GDP (BEA, thousands of chained dollars)", sorted(gdp.items()), "BEA")


# --------------------------------------------------------------------------- checks

# Plausible range for each metric. A value outside it is not necessarily wrong, but should be looked at.
RANGES = {
    "pop_g5": (-10, 30), "pop_g5_acs": (-15, 35), "college_share": (0, 60), "office_jobs_k": (0, 3000), "pop_g1": (-3, 6), "net_mig_per1k": (-25, 40), "intl_mig_per1k": (-2, 25), "hh_g5": (-5, 40),
    "med_hhi": (35000, 200000), "inc_g5_real": (-15, 25), "age65_share": (8, 40), "ba_share": (10, 70),
    "median_age": (25, 55), "lfpr": (45, 80), "wfh_share": (2, 35), "renter_share": (15, 60), "rental_vacancy": (1, 15),
    "median_rent": (600, 3500), "home_value": (90000, 1500000), "rent_to_income": (10, 40),
    "job_g1": (-6, 8), "job_g5": (-15, 35), "unemp": (1.5, 12), "unemp_chg": (-3, 3),
    "office_jobs_g5": (-25, 50), "health_jobs_g5": (-15, 50), "retail_jobs_g5": (-30, 40),
    "industrial_jobs_g5": (-30, 60), "leisure_jobs_g5": (-30, 50), "estabs_g5": (-10, 60),
    "office_jobs_share": (10, 45), "avg_pay": (40000, 200000), "permits_per1k": (0.3, 25), "permits_per_new_hh": (0.1, 3),
    "hpi_g1": (-15, 25), "hpi_cagr5": (-5, 20), "list_price": (100000, 2000000), "list_price_g1": (-25, 25),
    "inventory_g1": (-60, 150), "gdp_cagr5": (-5, 12), "fmr_2br": (700, 4500), "fmr_g1": (-10, 25), "fmr_cagr5": (-3, 15),
    "pcpi": (35000, 150000),
}


def run_checks(geos, records):
    out = []
    def chk(loc, name, ok, detail):
        out.append({"location": loc, "check": name, "status": "OK" if ok else "Review", "detail": detail})
    by = {}
    for r in records:
        by.setdefault(r["location"], {})[r["metric"]] = r
    us = next((g for g in geos if g.level == "us"), None)
    us_m = by.get(us.label, {}) if us else {}
    for g in geos:
        m = by.get(g.label, {})
        # two independent job counts should agree within a few percent
        ces, q = getattr(g, "ces_annual", {}), getattr(g, "qcew_total", None)
        if ces and q and q[1] and ces.get(q[0]):
            gap = (ces[q[0]] * 1000 / q[1] - 1) * 100
            chk(g.label, "Jobs: BLS CES vs QCEW, same year", -2 <= gap <= 12,
                f"{q[0]}: CES {ces[q[0]]:,.1f}K vs QCEW {q[1] / 1000:,.1f}K ({gap:+.1f}%). CES is a survey estimate "
                "that also counts jobs outside unemployment insurance, and the latest year isn't benchmarked to QCEW yet, "
                "so CES running a few to about 10% higher at metro level is normal. A gap outside -2% to +12% suggests a wrong area.")
        # two independent population counts
        ap, pep = getattr(g, "acs_pop", None), getattr(g, "pep_by_year", {})
        if ap and ap[1] and pep.get(ap[0]):
            gap = (ap[1] / pep[ap[0]] - 1) * 100
            chk(g.label, "Population: ACS vs Population Estimates, same year", abs(gap) <= 3,
                f"{ap[0]}: ACS {ap[1]:,.0f} vs estimates {pep[ap[0]]:,.0f} ({gap:+.1f}%)")
        # ranges
        for k, r in m.items():
            if k in RANGES and r["value"] is not None:
                lo, hi = RANGES[k]
                if not lo <= r["value"] <= hi:
                    chk(g.label, f"Range: {r['label']}", False, f"{r['value']} is outside the usual {lo} to {hi}; check the source link")
        # completeness and same-period comparisons with the US
        if g.level != "us":
            us_only = {"mortgage30", "mortgage30_chg", "treasury10", "cpi_g1"}
            missing = [us_m[k]["label"] for k in us_m if k not in us_only and (k not in m or m[k]["value"] is None)]
            chk(g.label, "Completeness versus the US row", not missing, "missing: " + "; ".join(missing) if missing else "all metrics present")
            for k, r in m.items():
                u = us_m.get(k)
                if u and r["period"].split(",")[0].split(" (")[0] != u["period"].split(",")[0].split(" (")[0]:
                    chk(g.label, f"Period differs from US: {r['label']}", False, f"{g.label}: {r['period']} / US: {u['period']}")
    return out


# --------------------------------------------------------------------------- main

def run(locations):
    global KEYS
    KEYS = load_keys()
    if not KEYS["bls"]:
        log("No BLS key in config.ini: BLS limits keyless use and drops annual averages. Add one (see README).")
    if not KEYS["census"]:
        log("No Census key in config.ini: fine for a few locations, add one if you hit limits.")
    if not KEYS["bea"]:
        log("No BEA key: per-capita personal income is skipped.")
    if not KEYS["fred"]:
        log("No FRED key: house prices, listings, GDP and rates are skipped.")
    if not KEYS["hud"]:
        log("No HUD token: Fair Market Rents are skipped.")

    print("Loading reference files...", flush=True)
    pop = PopEst()
    acs = ACS()
    cbsas, counties = [], []
    for cat_year in range((acs.latest or THIS_YEAR - 1), THIS_YEAR - 5, -1):
        cbsas = acs_catalog(cat_year, "cbsa")
        if cbsas:
            counties = acs_catalog(cat_year, "county")
            break
    if not cbsas:
        sys.exit("Could not load the list of metro areas from the Census API. Check your internet connection and Census key.")

    geos = []
    for t in locations:
        try:
            g = resolve(t, cbsas, counties)
        except ValueError as e:
            log(str(e))
            continue
        if g.level == "cbsa":
            g.counties = pop.counties_of(g.code)
        print(f'"{t}" -> {g.name} ({g.level} {g.code})', flush=True)
        geos.append(g)
    if not geos:
        sys.exit("No locations matched.")
    us = Geo("United States", "us", "00000", [], "benchmark")
    geos = [g for g in geos if g.level != "us"] + [us]
    for g in geos:
        g.label = g.name.replace(" Metro Area", "").replace(" Micro Area", "")

    print("Pulling BLS series...", flush=True)
    ids = ["CUUR0000SA0"]
    for g in geos:
        ids += ces_ids(g) + laus_ids(g)
    bls = bls_series(sorted(set(ids)), 2014, THIS_YEAR)
    cpi = annual(bls.get("CUUR0000SA0", []))
    # the US benchmark uses the same month as the locations (metro data comes out a month after national)
    bls_metrics.cap = {}
    for kind, idf in (("ces", ces_ids), ("laus", laus_ids)):
        lasts = []
        for g in geos:
            if g.level == "us":
                continue
            sid = next((s for s in idf(g) if s in bls), None)
            if sid and latest_month(bls[sid])[0]:
                lasts.append(latest_month(bls[sid])[0][:2])
        if lasts:
            bls_metrics.cap[kind] = min(lasts)
    qcew_metrics.cpi = cpi
    bea_metrics.cpi = cpi
    yrs = [y for y in (qcew_detail_year(g) for g in geos) if y]
    qcew_metrics.detail_year = min(yrs) if yrs else None
    if qcew_metrics.detail_year:
        log(f"QCEW industry figures use {qcew_metrics.detail_year} for every location, the latest year all of them have")
    if not cpi:
        log("CPI not available: real income growth is skipped")

    permits = Permits()
    company = None
    try:
        import market_sources as S
        S.M = sys.modules[__name__]  # share this module's tables even when run as a script
        if S.enabled():
            S.register()
            company = S.company_metrics
        else:
            log("Zillow, Redfin and Apartment List are switched off (company_sources = off)")
    except ImportError:
        log("market_sources.py not found next to this script: Zillow, Redfin and Apartment List skipped")
    records, employment = [], []
    stamp = NOW.strftime("%Y-%m-%d %H:%M")
    for g in geos:
        print(f"\n{g.label}", flush=True)

        def add(metric, value, period, url, g=g):
            label, unit, source, page = METRICS[metric]
            records.append({
                "location": g.label, "typed_as": g.typed, "geo_level": g.level, "geo_code": g.code,
                "metric": metric, "label": label, "value": None if value is None else round(value, 3),
                "unit": unit, "period": period, "source": source, "source_page": page,
                "request": redact(url), "retrieved": stamp,
            })

        for step, fn in (("population", lambda: pop.metrics(g, add)),
                         ("ACS", lambda: acs.metrics(g, add, cpi)),
                         ("BLS", lambda: bls_metrics(g, add, bls, employment)),
                         ("QCEW", lambda: qcew_metrics(g, add)),
                         ("permits", lambda: permits.metrics(g, add, acs)),
                         ("FRED", lambda: fred_metrics(g, add)),
                         ("HUD", lambda: hud_metrics(g, add)),
                         ("BEA", lambda: bea_metrics(g, add)),
                         ("Zillow, Redfin and Apartment List", lambda: company and company(g, add))):
            try:
                fn()
            except Exception as e:  # keep going: one broken source should not stop the rest
                log(f"{g.label}: {step} failed: {e}")
        got = sum(1 for r in records if r["location"] == g.label and r["value"] is not None)
        print(f"  {got} metrics", flush=True)

    seen = {}
    for r in records:
        seen[(r["location"], r["metric"])] = r
    records = list(seen.values())
    checks = run_checks(geos, records)
    write_outputs(geos, records, employment, checks)


def write_outputs(geos, records, employment, checks=()):
    OUT.mkdir(exist_ok=True)
    tag = NOW.strftime("%Y%m%d_%H%M")
    us_val = {r["metric"]: r["value"] for r in records if r["geo_level"] == "us"}
    for r in records:
        u = us_val.get(r["metric"])
        r["us_value"] = u
        r["vs_us"] = None if (u is None or r["value"] is None or r["geo_level"] == "us" or r["unit"] in ("thousands",)) \
            else round(r["value"] - u, 3)
    with open(OUT / f"time_series_{tag}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["location", "series", "date", "value", "source"])
        w.writeheader()
        w.writerows(TS)
    long_csv = OUT / f"market_pull_{tag}.csv"
    with open(long_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(records[0].keys()))
        w.writeheader()
        w.writerows(records)

    # wide file in the online scorecard's layout
    val = {(r["location"], r["metric"]): r["value"] for r in records}
    cols = [k for k in METRICS if any(r["metric"] == k for r in records)]
    with open(OUT / "markets.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["market", "state", "is_benchmark"] + cols)
        for g in geos:
            w.writerow([g.label.split(",")[0], g.state_label or "US", "yes" if g.level == "us" else "no"] +
                       ["" if val.get((g.label, c)) is None else val[(g.label, c)] for c in cols])
    with open(OUT / "employment.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["market", "year", "jobs_index"])
        for r in employment:
            w.writerow([r["market"].split(",")[0], r["year"], r["jobs_index"]])
    with open(OUT / "sources.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["metric", "source", "url", "as_of"])
        for m in cols:
            r = next((r for r in records if r["metric"] == m and r["geo_level"] == "us"), None) or \
                next((r for r in records if r["metric"] == m), None)
            if r:
                w.writerow([m, r["source"], r["source_page"], r["period"]])

    try:
        import pandas as pd
        df = pd.DataFrame(records)
        wide = df.pivot_table(index=["label", "unit"], columns="location", values="value", aggfunc="first")
        order = [k for k in METRICS]
        wide = wide.reindex(sorted(wide.index, key=lambda ix: order.index(next(k for k, v in METRICS.items() if v[0] == ix[0]))))
        wide = wide[[g.label for g in geos if g.label in wide.columns]]
        xl = OUT / f"market_pull_{tag}.xlsx"
        with pd.ExcelWriter(xl) as xw:
            wide.to_excel(xw, sheet_name="Scorecard")
            vs = df[df["geo_level"] != "us"].pivot_table(index=["label", "unit"], columns="location", values="vs_us", aggfunc="first")
            vs = vs.reindex([ix for ix in wide.index if ix in vs.index])
            vs = vs[[g.label for g in geos if g.label in vs.columns]]
            vs.to_excel(xw, sheet_name="Versus US")
            pd.DataFrame(TS).to_excel(xw, sheet_name="Time series", index=False)
            pd.DataFrame(list(checks), columns=["location", "check", "status", "detail"]).to_excel(xw, sheet_name="Checks", index=False)
            df.to_excel(xw, sheet_name="Detail", index=False)
            pd.DataFrame({"log": LOG}).to_excel(xw, sheet_name="Log", index=False)
        print(f"\nWrote {xl}")
    except Exception as e:
        print(f"\nExcel output skipped ({e}); CSVs are complete.")
    print(f"Wrote {long_csv}")
    print(f"Wrote {OUT / 'markets.csv'}, employment.csv, sources.csv (for the online scorecard)")
    review = [c for c in checks if c["status"] != "OK"]
    print(f"\nChecks: {len(checks) - len(review)} OK, {len(review)} to review (see the Checks sheet)")
    for c in review:
        print(f" - {c['location']}: {c['check']}: {c['detail']}")
    if LOG:
        print("\nNotes:")
        for m in LOG:
            print(" - " + m)


def main():
    ap = argparse.ArgumentParser(description="Pull market screening metrics for US metros and counties.")
    ap.add_argument("locations", nargs="*", help='e.g. "Raleigh, NC" "Baltimore County, MD" "cbsa:16700"')
    ap.add_argument("--file", help="text file with one location per line")
    a = ap.parse_args()
    locs = list(a.locations)
    if a.file:
        locs += [l.strip() for l in Path(a.file).read_text().splitlines() if l.strip() and not l.startswith("#")]
    if not locs:
        ap.error("give at least one location")
    run(locs)


if __name__ == "__main__":
    main()
