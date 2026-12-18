"""ZIP codes and place-name lookups.

ZIP pages: the Census publishes its survey (ACS 5-year) for ZIP Code Tabulation Areas (ZCTAs, the Census version of
5-digit ZIP codes), and Zillow publishes rents and home values by ZIP. Everything else (jobs, wages, permits) is only
published for counties and metros, so a ZIP page opens next to its main county and metro.

Main county: from Census files only. 2020 Census tract populations are split across ZIPs by land area (Census
2020 ZCTA-tract file), giving each county's share of the ZIP's residents; the largest is the main county. If that
fails, the ZCTA-county file's land-area shares are used instead (labelled). The town label is the Census place with
the most residents in the ZIP (land overlap times the place's 2020 population density).

Name lookups: many places people search for (Hunt Valley, MD) are not Census towns. The USGS Geographic Names file
lists them with a location; each is matched to the nearest ZIP and nearest Census town by straight-line distance,
so the search box can say where to look instead of "no match".
"""
import csv
import io
import json
import math
import re
import zipfile

import market_pull as M

REL = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_county20_natl.txt"
REL_TRACT = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_tract20_natl.txt"
REL_PLACE = "https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_place20_natl.txt"
GAZ = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/{y}_Gazetteer/{y}_Gaz_{kind}_national.zip"
GNIS = "https://prd-tnm.s3.amazonaws.com/StagedProducts/GeographicNames/DomesticNames/DomesticNames_AllStates_Text.zip"
ZILLOW = {"zhvi": "zhvi/Zip_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv", "zori": "zori/Zip_zori_uc_sfrcondomfr_sm_month.csv"}
ZIP_MIN_POP = 1000


def _tract_pop():
    """{11-digit tract: 2020 Census residents}, one Census API call per state (cached for good: 2020 doesn't change)."""
    import more_sources as X
    out = {}
    for fips in X.ALL_STATES + ["11"]:
        u = (f"https://api.census.gov/data/2020/dec/pl?get=P1_001N&for=tract:*&in=state:{fips}%20county:*"
             + (f"&key={M.KEYS['census']}" if M.KEYS.get("census") else ""))
        try:
            body = M.cached(u, f"pl2020_tracts_{fips}.json", 3650)
            rows = json.loads(body) if body else []
        except Exception as e:  # noqa: BLE001
            M.log(f"ZIPs: 2020 tract counts failed for state {fips}: {M.redact(str(e))[:120]}")
            rows = []
        for r in rows[1:]:
            d = dict(zip(rows[0], r))
            out[d["state"] + d["county"] + d["tract"]] = int(d["P1_001N"] or 0)
    return out


def _place_pop():
    """{7-digit place GEOID: 2020 Census residents}, one call per state (cached for good)."""
    import more_sources as X
    out = {}
    for fips in X.ALL_STATES + ["11"]:
        u = (f"https://api.census.gov/data/2020/dec/pl?get=P1_001N&for=place:*&in=state:{fips}"
             + (f"&key={M.KEYS['census']}" if M.KEYS.get("census") else ""))
        try:
            body = M.cached(u, f"pl2020_places_{fips}.json", 3650)
            rows = json.loads(body) if body else []
        except Exception as e:  # noqa: BLE001
            M.log(f"ZIPs: 2020 place counts failed for state {fips}: {M.redact(str(e))[:120]}")
            rows = []
        for r in rows[1:]:
            d = dict(zip(rows[0], r))
            out[d["state"] + d["place"]] = int(d["P1_001N"] or 0)
    return out


def _rel(url, name, other):
    """Rows of a Census 2020 ZCTA relationship file: (zcta, other GEOID, land area of the part, land area of other)."""
    body = M.cached(url, name, 3650)
    if not body:
        return
    for r in csv.DictReader(io.StringIO(body.decode("utf-8-sig", "replace")), delimiter="|"):
        z, o, a = r.get("GEOID_ZCTA5_20"), r.get(f"GEOID_{other}_20"), M.num(r.get("AREALAND_PART"))
        if z and o and a:
            yield z, o, a, M.num(r.get(f"AREALAND_{other}_20")) or 0, r.get(f"NAMELSAD_{other}_20") or ""


def zip_county():
    """{zcta: {"county", "share", "how", "city", "others": [(county, share)]}}, from Census files only.
    County shares are by 2020 population: each tract's residents are split across the ZIPs it touches by land area
    (tracts nest in counties, so the county split is exact up to that one step). The town label is the Census
    place with the most residents in the ZIP (land overlap times the place's 2020 density)."""
    parts, how = {}, None
    tp = _tract_pop()
    if tp:
        for z, t, a, ta, _ in _rel(REL_TRACT, "zcta_tract_rel2020.txt", "TRACT"):
            if ta and t in tp:
                parts.setdefault(z, {})[t[:5]] = parts.get(z, {}).get(t[:5], 0) + tp[t] * a / ta
        parts = {z: cs for z, cs in parts.items() if sum(cs.values()) > 0}
        how = "2020 Census population"
    if not parts:
        for z, c, a, _, _ in _rel(REL, "zcta_county_rel2020.txt", "COUNTY"):
            parts.setdefault(z, {})[c] = parts.get(z, {}).get(c, 0) + a
        how = "land area (Census 2020 ZCTA-county file)"
    city = {}
    try:
        best = {}
        ppop = _place_pop()
        for z, pl, a, pa, nm in _rel(REL_PLACE, "zcta_place_rel2020.txt", "PLACE"):
            w = a * ppop[pl] / pa if pl in ppop and pa else a * 1e-9  # residents, assuming even density in the place
            if w > best.get(z, (0,))[0]:
                best[z] = (w, pl, nm)
        for z, (a, pl, nm) in best.items():
            city[z] = (re.sub(r" (CDP|city|town|village|borough|municipality|city and borough)$", "", nm), M.FIPS_TO_ABBR.get(pl[:2], ""))
    except Exception as e:  # noqa: BLE001
        M.log(f"ZIPs: ZCTA-place file failed ({e}); ZIP labels use the county")
    out = {}
    for z, cs in parts.items():
        tot = sum(cs.values()) or 1
        order = sorted(cs, key=lambda c: -cs[c])
        out[z] = {"county": order[0], "share": round(cs[order[0]] / tot * 100), "how": how, "city": city.get(z),
                  "others": [(c, round(cs[c] / tot * 100)) for c in order[1:] if cs[c] / tot >= 0.01]}
    M.log(f"ZIPs: main county for {len(out):,} ZIPs, by {how}; town label for {len(city):,}")
    return out


class ZipZillow:
    def __init__(self):
        self.t = {}
        for kind, f in ZILLOW.items():
            url = f"{M.ZILLOW_BASE}/{f}" if hasattr(M, "ZILLOW_BASE") else f"https://files.zillowstatic.com/research/public_csvs/{f}"
            out = {}
            try:
                body = M.cached(url, "zillow_" + f.split("/")[1], 7)
            except Exception as e:  # noqa: BLE001
                M.log(f"ZIPs: Zillow {kind} failed: {e}")
                body = None
            if body:
                r = csv.reader(io.StringIO(body.decode("utf-8", "replace")))
                hdr = next(r)
                col = {h: i for i, h in enumerate(hdr)}
                dates = [(i, h) for i, h in enumerate(hdr) if re.match(r"\d{4}-\d{2}-\d{2}$", h)][-133:]  # 11 years
                for row in r:
                    z = row[col["RegionName"]].strip().zfill(5)
                    out[z] = [(h, M.num(row[i])) for i, h in dates if i < len(row) and M.num(row[i]) is not None]
                del body
            self.t[kind] = (out, url)
            M.log(f"Zillow {kind.upper()} ZIPs: {len(out):,}")

    def metrics(self, z, add, geo, series_metrics, page):
        for kind, (out, url) in self.t.items():
            pts = out.get(z)
            if pts:
                series_metrics(add, pts, kind, page)
                M.ts_add(geo, f"{kind} (Zillow)", pts[-72:], "Zillow Research")


def _gaz(kind):
    """Census Gazetteer centroids: {GEOID: (lat, lon, name)} for 'zcta' or 'place'."""
    for y in range(M.THIS_YEAR - 1, M.THIS_YEAR - 4, -1):
        url = GAZ.format(y=y, kind="zcta" if kind == "zcta" else "place")
        try:
            body = M.cached(url, f"gaz_{y}_{kind}.zip", 3650)
        except Exception:  # noqa: BLE001
            body = None
        if not body:
            continue
        try:
            zf = zipfile.ZipFile(io.BytesIO(body))
            text = zf.read(zf.namelist()[0]).decode("latin-1")
        except Exception:  # noqa: BLE001
            continue
        out = {}
        first = text.split("\n", 1)[0]
        for r in csv.DictReader(io.StringIO(text), delimiter="|" if "|" in first else "\t"):  # 2025 files use |, older tabs
            r = {k.strip(): (v or "").strip() for k, v in r.items() if k}
            lat, lon = M.num(r.get("INTPTLAT")), M.num(r.get("INTPTLONG"))
            if lat is not None and lon is not None:
                out[r["GEOID"]] = (lat, lon, r.get("NAME", ""))
        return out
    return {}


class Grid:
    """Nearest point by straight-line distance, bucketed in 0.5-degree cells."""

    def __init__(self, pts):
        self.cells = {}
        for k, (lat, lon, *_) in pts.items():
            self.cells.setdefault((int(lat * 2), int(lon * 2)), []).append((lat, lon, k))

    def nearest(self, lat, lon, keep=None):
        ci, cj = int(lat * 2), int(lon * 2)
        best = None
        for ring in range(0, 3):
            for i in range(ci - ring, ci + ring + 1):
                for j in range(cj - ring, cj + ring + 1):
                    if max(abs(i - ci), abs(j - cj)) != ring:
                        continue
                    for la, lo, k in self.cells.get((i, j), []):
                        if keep and not keep(k):
                            continue
                        d = (la - lat) ** 2 + ((lo - lon) * math.cos(math.radians(lat))) ** 2
                        if best is None or d < best[0]:
                            best = (d, k)
            if best:
                return best[1], math.sqrt(best[0]) * 69.0  # miles
        return None, None


# Common unofficial area names that brokers search for, with the ZIP(s) that cover them. These override the
# nearest-centroid guess, which can pick a neighbouring ZIP (Hunt Valley's nearest ZIP centre is 21093, but Hunt
# Valley itself is in 21030). name|st: (ZIPs, county GEOID, closest Census town GEOID, its name)
CURATED = {
    "hunt valley|md": (["21030", "21031"], "24005", "2418250", "Cockeysville CDP"),
    "harbor east|md": (["21202"], "24510", "2404000", "Baltimore city"),
    "inner harbor|md": (["21202"], "24510", "2404000", "Baltimore city"),
    "fells point|md": (["21231"], "24510", "2404000", "Baltimore city"),
    "canton|md": (["21224"], "24510", "2404000", "Baltimore city"),
    "federal hill|md": (["21230"], "24510", "2404000", "Baltimore city"),
    "mount vernon|md": (["21201", "21202"], "24510", "2404000", "Baltimore city"),
    "north hills|nc": (["27609"], "37183", "3755000", "Raleigh city"),
    "brier creek|nc": (["27617"], "37183", "3755000", "Raleigh city"),
    "ballantyne|nc": (["28277"], "37119", "3712000", "Charlotte city"),
    "southpark|nc": (["28211"], "37119", "3712000", "Charlotte city"),
    "buckhead|ga": (["30305", "30326", "30327"], "13121", "1304000", "Atlanta city"),
    "crystal city|va": (["22202"], "51013", "5103000", "Arlington CDP"),
    "rosslyn|va": (["22209"], "51013", "5103000", "Arlington CDP"),
    "ballston|va": (["22203", "22201"], "51013", "5103000", "Arlington CDP"),
}


def aliases(place_names, zip_ids, town_ids, out_dir):
    """data/alias/<letter>.json: {"hunt valley|md": [zip, county id, nearest town id, town name, miles]} for USGS
    populated places that are not Census towns. place_names: set of 'name|st' already searchable."""
    try:
        body = M.cached(GNIS, "gnis_domestic_names.zip", 180)
    except Exception as e:  # noqa: BLE001
        M.log(f"Name lookup: USGS names file failed ({e}); 'not found' searches get no suggestion")
        return 0
    if not body:
        return 0
    zc, pl = _gaz("zcta"), _gaz("place")
    if not zc:
        M.log("Name lookup: no Census ZIP centroids; skipped")
        return 0
    zgrid = Grid({k: v for k, v in zc.items() if k in zip_ids})
    pgrid = Grid({k: v for k, v in pl.items() if f"place-{k}" in town_ids})
    zf = zipfile.ZipFile(io.BytesIO(body))
    shards = {}
    n = 0
    for name in [x for x in zf.namelist() if x.lower().endswith(".txt")]:  # the national file holds one text file per state
        with zf.open(name) as fh:
            for r in csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8-sig", errors="replace"), delimiter="|"):
                if r.get("feature_class") != "Populated Place" or "(historical)" in (r.get("feature_name") or ""):
                    continue
                st = M.FIPS_TO_ABBR.get((r.get("state_numeric") or "").zfill(2))
                nm = (r.get("feature_name") or "").strip()
                lat, lon = M.num(r.get("prim_lat_dec")), M.num(r.get("prim_long_dec"))
                if not st or not nm or not lat or not lon:
                    continue
                key = f"{nm.lower()}|{st.lower()}"
                if key in place_names:
                    continue
                z, zmi = zgrid.nearest(lat, lon)
                if not z or zmi > 15:
                    continue
                p, pmi = pgrid.nearest(lat, lon)
                county = (r.get("state_numeric") or "").zfill(2) + (r.get("county_numeric") or "").zfill(3)
                rec = [z, f"county-{county}", f"place-{p}" if p else "", pl[p][2] if p else "", round(pmi, 1) if pmi else None]
                letter = re.sub(r"[^a-z]", "", nm.lower())[:1] or "_"
                shard = shards.setdefault(letter, {})
                if key in shard:  # same name twice in a state (subdivisions): keep the first, it is usually the main one
                    continue
                shard[key] = rec
                n += 1
    for key, (zs, county, town, tname) in CURATED.items():  # [zip, county, town, town name, miles, all ZIPs, curated]
        zs = [z for z in zs if z in zip_ids]
        if not zs or key in place_names:
            continue
        letter = re.sub(r"[^a-z]", "", key)[:1] or "_"
        shards.setdefault(letter, {})[key] = [zs[0], f"county-{county}", f"place-{town}" if f"place-{town}" in town_ids else "",
                                              tname if f"place-{town}" in town_ids else "", None, zs, 1]
    out_dir.mkdir(parents=True, exist_ok=True)
    for letter in "abcdefghijklmnopqrstuvwxyz_":  # every letter has a file, so a lookup never hits a missing page
        shards.setdefault(letter, {})
    for letter, d in shards.items():
        (out_dir / f"{letter}.json").write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
    M.log(f"Name lookup: {n:,} named places that are not Census towns, matched to their nearest ZIP and town")
    return n
