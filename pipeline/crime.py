"""FBI crime rates for counties and metros, from the FBI Crime Data Explorer (CDE) API.

Two parts:

1. pull() runs in its own scheduled GitHub Action (.github/workflows/crime.yml) with the api.data.gov key from the
   DATA_GOV_API_KEY secret. It asks the CDE for every law enforcement agency, then for each agency's monthly
   violent and property offense counts and the population it serves, and saves a compact file (crime_agencies.json
   on the crime-data branch). There are about 19,000 agencies and two requests each, so a run stops after a time
   budget and the next run carries on from its cache. The key is only ever used there, never in the browser.

2. CrimeData (used by national.py) reads that file and builds county and metro figures:
   - An agency counts for a year only if it reported all 12 months. Its offenses go to the county the CDE assigns
     it to (the first county listed, for agencies that span several).
   - Rate = offenses of fully reporting agencies / residents those agencies serve x 1,000. Agencies that serve no
     residents of their own (state police, campus police) add offenses but no population, as in the FBI's own
     tables.
   - Coverage = residents served by fully reporting agencies / the county's Census population. Under 80%:
     "Not reliable (incomplete reporting)" instead of a number.
   - 5-year change compares the same agencies in both years (both full years), so a change in who reports can't
     pass for a change in crime.
   Shown for counties and metros only: agency areas don't line up with town limits.
"""
import json
import os
import re
import time
from pathlib import Path

import market_pull as M

CDE = "https://api.usa.gov/crime/fbi/cde"
PAGE = "https://cde.ucr.cjis.gov/"
SRC = "FBI Crime Data Explorer (agency reports)"
OUT = Path(__file__).resolve().parent / "crime_agencies.json"
MIN_COVER = 0.80
OFFENSES = {"v": "violent-crime", "p": "property-crime"}
METRICS = {
    "crime_violent_rate": ("Violent crimes per 1,000 residents (FBI, reporting agencies)", "per 1,000", SRC, PAGE),
    "crime_violent_g5": ("Violent crime rate, 5-year change (same agencies both years)", "%", SRC, PAGE),
    "crime_property_rate": ("Property crimes per 1,000 residents (FBI, reporting agencies)", "per 1,000", SRC, PAGE),
    "crime_property_g5": ("Property crime rate, 5-year change (same agencies both years)", "%", SRC, PAGE),
}
BETTER = {k: -1 for k in METRICS}  # lower is better for colour and rank; never a verdict or screener input
RANGES = {"crime_violent_rate": (0, 40), "crime_property_rate": (0, 120), "crime_violent_g5": (-80, 300),
          "crime_property_g5": (-80, 300)}


def register():
    M.METRICS.update(METRICS)
    M.RANGES.update(RANGES)


# ------------------------------------------------------------------ 1. pull (crime workflow only)
class Skip(Exception):
    """One agency the CDE keeps failing on: recorded as missing, the pull goes on."""


STATS = {"ok": 0, "429": 0, "err": 0, "skipped": 0}


def _get(path, key):
    import urllib.error
    import urllib.request
    url = f"{CDE}{path}{'&' if '?' in path else '?'}API_KEY={key}"
    last = None
    for i in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=M.UA), timeout=120) as r:
                STATS["ok"] += 1
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            last = e.code
            if e.code in (400, 404):
                return None
            if e.code == 429:  # over the hourly limit: wait for the window to roll over
                STATS["429"] += 1
                print(f"  429 after {STATS['ok']:,} requests; waiting", flush=True)
                time.sleep(300)
                continue
        except Exception as e:  # noqa: BLE001
            last = type(e).__name__
        STATS["err"] += 1
        time.sleep(10 * 2 ** i)
    raise Skip(f"{path.split('?')[0]} failed ({last})")


def _year_sums(d, name, state, first, last):
    """{year: offenses} for full-year reporters only, and {year: population served} from a CDE agency answer."""
    acts = (d.get("offenses") or {}).get("actuals") or {}
    mine = next((v for k, v in acts.items() if k == f"{name} Offenses"), None)
    if mine is None:  # the agency's own series is the one that isn't the state's or the nation's
        cands = [v for k, v in acts.items() if k.endswith(" Offenses") and not k.startswith(("United States", state))]
        mine = cands[0] if len(cands) == 1 else None
    pops = ((d.get("populations") or {}).get("population") or {})
    pmine = pops.get(name) or next((v for k, v in pops.items() if not k.startswith(("United States", state))), None)
    out, pop = {}, {}
    for y in range(first, last + 1):
        months = [(mine or {}).get(f"{m:02d}-{y}") for m in range(1, 13)]
        out[y] = sum(months) if all(v is not None for v in months) else None
        p = [(pmine or {}).get(f"{m:02d}-{y}") for m in range(1, 13)]
        p = [v for v in p if v is not None]
        pop[y] = max(p) if p else 0
    return out, pop


def latest_year(key):
    """The newest year with all 12 months published nationally."""
    for y in range(M.THIS_YEAR - 1, M.THIS_YEAR - 4, -1):
        d = _get(f"/summarized/national/violent-crime?from=01-{y}&to=12-{y}", key)
        acts = ((d or {}).get("offenses") or {}).get("actuals") or {}
        us = next((v for k, v in acts.items() if k.startswith("United States Offenses")), {})
        if len([m for m in us if m.endswith(str(y))]) == 12:
            return y
    return None


def pull(cache_dir, budget_minutes=320):
    key = os.environ.get("DATA_GOV_API_KEY", "").strip()
    if not key:
        print("Crime: no DATA_GOV_API_KEY; nothing pulled")
        return False
    M.KEYS["datagov"] = key  # so any logged request has the key replaced (M.redact)
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    last = latest_year(key)
    if not last:
        print("Crime: the CDE answered no recent full year")
        return False
    first = last - 5
    us = {}
    for c, off in OFFENSES.items():
        d = _get(f"/summarized/national/{off}?from=01-{first}&to=12-{last}", key) or {}
        acts = (d.get("offenses") or {}).get("actuals") or {}
        us_off = next((v for k, v in acts.items() if k.startswith("United States Offenses")), {})
        part = ((d.get("populations") or {}).get("participated_population") or {}).get("United States") or {}
        allp = ((d.get("populations") or {}).get("population") or {}).get("United States") or {}
        for y in range(first, last + 1):
            ms = [us_off.get(f"{m:02d}-{y}") for m in range(1, 13)]
            us.setdefault(str(y), {})[c] = sum(ms) if all(v is not None for v in ms) else None
            us[str(y)]["pop"] = part.get(f"12-{y}") or part.get(f"01-{y}")
            us[str(y)]["all"] = allp.get(f"12-{y}") or allp.get(f"01-{y}")
    agencies, done, todo = [], 0, 0
    for st in sorted(M.STATES):
        f = cache / f"agencies_{st}.json"
        if f.exists() and time.time() - f.stat().st_mtime < 30 * 86400:
            lst = json.loads(f.read_text())
        else:
            try:
                d = _get(f"/agency/byStateAbbr/{st}", key) or {}
            except Skip as e:
                print(f"  skipped agency list {st}: {e}", flush=True)
                continue
            lst = [a for v in (d.values() if isinstance(d, dict) else []) for a in (v if isinstance(v, list) else [])]
            f.write_text(json.dumps(lst))
        for a in lst:
            ori = a.get("ori")
            if not ori:
                continue
            rec = {"ori": ori, "st": st, "name": a.get("agency_name") or "", "type": a.get("agency_type_name") or "",
                   "counties": a.get("counties") or ""}
            for c, off in OFFENSES.items():
                cf = cache / f"{ori}_{c}_{first}_{last}.json"
                if cf.exists():
                    rec[c], rec["pop"] = json.loads(cf.read_text())
                    continue
                if (time.time() - t0) / 60 > budget_minutes:
                    todo += 1
                    continue
                try:
                    d = _get(f"/summarized/agency/{ori}/{off}?from=01-{first}&to=12-{last}", key) or {}
                except Skip as e:  # not cached, so the next run asks again
                    STATS["skipped"] += 1
                    print(f"  skipped {ori} {off}: {e}", flush=True)
                    todo += 1
                    continue
                sums, pop = _year_sums(d, rec["name"], M.STATES[st][1], first, last)
                cf.write_text(json.dumps([sums, pop]))
                rec[c], rec["pop"] = sums, pop
                done += 1
                if done % 500 == 0:
                    print(f"  {done:,} requests this run, {(time.time() - t0) / 60:.0f} min, state {st}, {STATS}", flush=True)
            agencies.append(rec)
    complete = todo == 0
    OUT.write_text(json.dumps({"first": first, "last": last, "complete": complete, "us": us,
                               "pulled": M.NOW.strftime("%Y-%m-%d"), "agencies": agencies}, separators=(",", ":")))
    print(f"Crime {first}-{last}: {len(agencies):,} agencies, {done:,} new requests, {todo:,} left for the next run; {STATS}")
    return complete


# ------------------------------------------------------------------ 2. figures (national build)
def _norm(name):
    n = re.sub(r"[^a-z ]", "", name.lower().replace("saint ", "st ").replace("st. ", "st "))
    return re.sub(r" (county|parish|borough|census area|city and borough|municipality|municipio)$", "", n).strip()


class CrimeData:
    def __init__(self, county_names, county_pop):
        """county_names: {fips5: 'Baltimore County, MD'}; county_pop: {fips5: residents} (latest estimates)."""
        self.by_county, self.us, self.last, self.first = {}, {}, None, None
        if not OUT.exists():
            M.log("Crime: no crime_agencies.json (the crime workflow hasn't finished a pull yet); crime rows skipped")
            return
        d = json.loads(OUT.read_text())
        self.first, self.last, self.us = d["first"], d["last"], d["us"]
        self.pop = county_pop
        look = {}
        for f, nm in county_names.items():
            place, st = nm.rsplit(", ", 1)
            look[(st, _norm(place))] = f
            if place.lower().endswith(" city") and not place.lower().startswith("baltimore county"):
                look[(st, _norm(place) + " city")] = f
        miss = 0
        for a in d["agencies"]:
            first_c = (a.get("counties") or "").split(",")[0].strip()
            f = look.get((a["st"], _norm(first_c))) or look.get((a["st"], _norm(first_c) + " city"))
            if not f:
                if a.get("pop") and any((a.get("pop") or {}).values()):
                    miss += 1
                continue
            self.by_county.setdefault(f, []).append(a)
        M.log(f"Crime {self.first}-{self.last}: {sum(len(v) for v in self.by_county.values()):,} agencies placed in "
              f"{len(self.by_county):,} counties; {miss:,} agencies serving residents had no county we could match"
              + ("" if d.get("complete") else " (pull still in progress: some agencies missing)"))

    def _sum(self, agencies, years):
        """Offenses and served population over agencies with a full year in every one of `years`."""
        out = {y: {"v": 0, "p": 0, "pop": 0} for y in years}
        for a in agencies:
            ok = all((a.get(c) or {}).get(str(y)) is not None for y in years for c in ("v", "p"))
            if not ok:
                continue
            for y in years:
                for c in ("v", "p"):
                    out[y][c] += a[c][str(y)]
                out[y]["pop"] += (a.get("pop") or {}).get(str(y)) or 0
        return out

    def metrics(self, g, add):
        if not self.last or g.level not in ("county", "cbsa", "us"):
            return
        y0, y1 = self.first, self.last
        per = f"{y1}"
        if g.level == "us":
            u = self.us.get(str(y1)) or {}
            uo = self.us.get(str(y0)) or {}
            if u.get("pop"):
                cov = u["pop"] / (u.get("all") or u["pop"])
                note = f"{y1}, agencies covering {cov:.0%} of residents reported"
                for c, k in (("v", "crime_violent"), ("p", "crime_property")):
                    if u.get(c) is not None:
                        add(f"{k}_rate", u[c] / u["pop"] * 1000, note, PAGE)
                        if uo.get(c) and uo.get("pop"):
                            add(f"{k}_g5", ((u[c] / u["pop"]) / (uo[c] / uo["pop"]) - 1) * 100, f"{y0} to {y1}", PAGE)
            return
        counties = [g.code] if g.level == "county" else list(getattr(g, "counties", []))
        ags = [a for c in counties for a in self.by_county.get(c, [])]
        resid = sum(self.pop.get(c) or 0 for c in counties)
        if not ags or not resid:
            return
        now = self._sum(ags, [y1])[y1]
        cov = now["pop"] / resid
        sup = getattr(g, "suppressed", None)
        if sup is None:
            g.suppressed = sup = {}
        if cov < MIN_COVER:
            why = (f"Not reliable (incomplete reporting): agencies covering only {cov:.0%} of residents reported all of "
                   f"{y1} to the FBI (needs {MIN_COVER:.0%})")
            for k in METRICS:
                sup[k] = why
            return
        note = f"{per}, agencies covering {min(cov, 1):.0%} of residents reported"
        add("crime_violent_rate", now["v"] / now["pop"] * 1000, note, PAGE)
        add("crime_property_rate", now["p"] / now["pop"] * 1000, note, PAGE)
        both = self._sum(ags, [y0, y1])
        cov2 = both[y1]["pop"] / resid
        if cov2 >= MIN_COVER and both[y0]["pop"]:
            for c, k in (("v", "crime_violent_g5"), ("p", "crime_property_g5")):
                if both[y0][c]:
                    a = both[y1][c] / both[y1]["pop"]
                    b = both[y0][c] / both[y0]["pop"]
                    add(k, (a / b - 1) * 100, f"{y0} to {y1}, agencies covering {min(cov2, 1):.0%} of residents "
                                               f"reported both years", PAGE)
        else:
            for k in ("crime_violent_g5", "crime_property_g5"):
                sup[k] = (f"Not reliable (incomplete reporting): agencies reporting full years in both {y0} and {y1} "
                          f"cover only {cov2:.0%} of residents (needs {MIN_COVER:.0%})")


if __name__ == "__main__":
    import sys
    M.CACHE = Path(__file__).resolve().parent / "cache"
    ok = pull(sys.argv[1] if len(sys.argv) > 1 else "crime_cache",
              float(sys.argv[2]) if len(sys.argv) > 2 else 320)
    sys.exit(0)
