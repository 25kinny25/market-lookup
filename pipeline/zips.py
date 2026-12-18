"""ZIP codes and place-name lookups.

ZIP pages: the Census publishes its survey (ACS 5-year) for ZIP Code Tabulation Areas (ZCTAs, the Census version of
5-digit ZIP codes), and Zillow publishes rents and home values by ZIP. Everything else (jobs, wages, permits) is only
published for counties and metros, so a ZIP page opens next to its main county and metro.

Main county: HUD's USPS ZIP-county crosswalk gives each county's share of the ZIP's residential addresses (needs the
HUD token); without it, the Census 2020 ZCTA-county file gives the share of land area instead (labelled).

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
HUD = "https://www.huduser.gov/hudapi/public/usps?type=2&query=All"
GAZ = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/{y}_Gazetteer/{y}_Gaz_{kind}_national.zip"
GNIS = "https://prd-tnm.s3.amazonaws.com/StagedProducts/GeographicNames/DomesticNames/DomesticNames_AllStates_Text.zip"
ZILLOW = {"zhvi": "zhvi/Zip_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv", "zori": "zori/Zip_zori_uc_sfrcondomfr_sm_month.csv"}
ZIP_MIN_POP = 1000


def zip_county():
    """{zcta: {"county", "share", "how", "city", "others": [(county, share)]}}"""
    parts = {}
    city = {}
    how = None
    if M.KEYS.get("hud"):
        try:
            status, body = M.http(HUD, headers={"Authorization": f"Bearer {M.KEYS['hud']}"}, timeout=300, tries=3)
            if status == 200 and body:
                res = (json.loads(body).get("data") or {}).get("results") or []
                for r in res:
                    z, c, w = str(r.get("zip", "")).zfill(5), str(r.get("geoid", "")).zfill(5), M.num(r.get("res_ratio"))
                    if w is None:
                        continue
                    parts.setdefault(z, {})[c] = parts.get(z, {}).get(c, 0) + w
                    if r.get("city"):
                        city[z] = (str(r["city"]).title(), r.get("state") or "")
                if parts:
                    how = "residential addresses (HUD-USPS ZIP crosswalk)"
            else:
                M.log(f"ZIPs: HUD ZIP-county crosswalk answered {status}; using Census land-area shares")
        except Exception as e:  # noqa: BLE001
            M.log(f"ZIPs: HUD ZIP-county crosswalk failed ({M.redact(str(e))[:120]}); using Census land-area shares")
    if not parts:
        body = M.cached(REL, "zcta_county_rel2020.txt", 3650)
        if body:
            for r in csv.DictReader(io.StringIO(body.decode("utf-8-sig", "replace")), delimiter="|"):
                z, c, a = r.get("GEOID_ZCTA5_20"), r.get("GEOID_COUNTY_20"), M.num(r.get("AREALAND_PART"))
                if z and c and a:
                    parts.setdefault(z, {})[c] = parts.get(z, {}).get(c, 0) + a
            how = "land area (Census 2020 ZCTA-county file)"
    out = {}
    for z, cs in parts.items():
        tot = sum(cs.values()) or 1
        order = sorted(cs, key=lambda c: -cs[c])
        out[z] = {"county": order[0], "share": round(cs[order[0]] / tot * 100), "how": how, "city": city.get(z),
                  "others": [(c, round(cs[c] / tot * 100)) for c in order[1:] if cs[c] / tot >= 0.01]}
    M.log(f"ZIPs: main county for {len(out):,} ZIPs, by {how}")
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
    out_dir.mkdir(parents=True, exist_ok=True)
    for letter in "abcdefghijklmnopqrstuvwxyz_":  # every letter has a file, so a lookup never hits a missing page
        shards.setdefault(letter, {})
    for letter, d in shards.items():
        (out_dir / f"{letter}.json").write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
    M.log(f"Name lookup: {n:,} named places that are not Census towns, matched to their nearest ZIP and town")
    return n
