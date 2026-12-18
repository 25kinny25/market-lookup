"""Maintenance probe: checks file layouts and pulls official figures for spot checks. Output never published.
Keys are never printed (every printed URL is redacted)."""
import csv, io, json, os, urllib.request, zipfile
UA = {"User-Agent": "market-lookup-probe/1.0"}
CK = os.environ.get("CENSUS_API_KEY", "")
HK = os.environ.get("HUD_API_TOKEN", "")
def red(s):
    for k in (CK, HK, os.environ.get("FRED_API_KEY", ""), os.environ.get("BLS_API_KEY", ""), os.environ.get("BEA_API_KEY", "")):
        if k:
            s = s.replace(k, "KEY")
    return s
def getb(u, headers=None):
    try:
        h = dict(UA); h.update(headers or {})
        with urllib.request.urlopen(urllib.request.Request(u, headers=h), timeout=120) as r:
            return r.read()
    except Exception as e:
        return f"ERR {red(str(e))[:200]}".encode()
get = lambda u, headers=None: getb(u, headers).decode("utf-8", "replace")
census = lambda path: get(f"https://api.census.gov/data/{path}" + (f"&key={CK}" if CK else ""))
def show(tag, body, n=700):
    print(f"## {tag}\n{red(body)[:n]}\n", flush=True)

b = census("2020/dec/pl?get=P1_001N&for=county%20(or%20part):*&in=state:24%20place:*")
show("PL wildcard MD", b, 300); print("rows:", b.count("\n"))
for y in (2025, 2024):
    for kind in ("zcta", "place"):
        raw = getb(f"https://www2.census.gov/geo/docs/maps-data/data/gazetteer/{y}_Gazetteer/{y}_Gaz_{kind}_national.zip")
        if raw.startswith(b"ERR"):
            print("GAZ", y, kind, raw[:80]); continue
        z = zipfile.ZipFile(io.BytesIO(raw)); t = z.read(z.namelist()[0]).decode("latin-1")
        print("GAZ", y, kind, z.namelist(), repr(t[:300]))
hud = get("https://www.huduser.gov/hudapi/public/usps?type=2&query=21030", {"Authorization": f"Bearer {HK}"})
show("HUD usps 21030", hud, 900)
hud = getb("https://www.huduser.gov/hudapi/public/usps?type=2&query=All", {"Authorization": f"Bearer {HK}"})
print("HUD All bytes:", len(hud), red(hud[:300].decode("utf-8", "replace")))
for y in (2025,):
    show(f"ACS5 {y} zcta", census(f"{y}/acs/acs5?get=NAME,B01003_001E&for=zip%20code%20tabulation%20area:21204"), 300)
    show(f"ACS5 {y} place", census(f"{y}/acs/acs5?get=NAME,B19013_001E&for=place:78425&in=state:24"), 300)
show("ACS5 2019 zcta no state", census("2019/acs/acs5?get=NAME,B01003_001E&for=zip%20code%20tabulation%20area:21204"), 300)
show("ACS5 2019 zcta in state", census("2019/acs/acs5?get=NAME,B01003_001E&for=zip%20code%20tabulation%20area:21204&in=state:24"), 300)
for path in ("2025/acs/acs1?get=NAME,B19013_001E,B01003_001E&for=county:005,003,027,001,031,033&in=state:24",
             "2025/acs/acs1?get=NAME,B19013_001E&for=county:183&in=state:37",
             "2025/acs/acs1?get=NAME,B19013_001E&for=metropolitan%20statistical%20area/micropolitan%20statistical%20area:12580,38300,39580,12420"):
    show(path.split("for=")[1][:40], census(path), 900)
show("PEP 2025 counties", census("2025/pep/charv?get=NAME,POP&for=county:005,001&in=state:24"), 400)
