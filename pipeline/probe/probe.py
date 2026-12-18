"""Maintenance probe: checks API geographies and pulls official figures for spot checks. Output never published.
Keys are never printed (every printed URL is redacted)."""
import csv, io, json, os, re, urllib.request
UA = {"User-Agent": "market-lookup-probe/1.0"}
CK = os.environ.get("CENSUS_API_KEY", "")
FK = os.environ.get("FRED_API_KEY", "")
def red(s):
    for k in (CK, FK, os.environ.get("BLS_API_KEY", ""), os.environ.get("BEA_API_KEY", "")):
        if k:
            s = s.replace(k, "KEY")
    return s
def get(u, data=None, headers=None):
    try:
        h = dict(UA); h.update(headers or {})
        with urllib.request.urlopen(urllib.request.Request(u, data=data, headers=h), timeout=90) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:
        return f"ERR {red(str(e))[:200]}"
def census(path):
    return get(f"https://api.census.gov/data/{path}" + (f"&key={CK}" if CK else ""))
def show(tag, body, n=600):
    print(f"## {tag}\n{red(body)[:n]}\n", flush=True)

# 1. place-by-county split (2020 census)
show("PL raleigh", census("2020/dec/pl?get=NAME,P1_001N&for=county%20(or%20part):*&in=state:37%20place:55000"))
show("PL towson", census("2020/dec/pl?get=NAME,P1_001N&for=county%20(or%20part):*&in=state:24%20place:78425"))
show("PL austin", census("2020/dec/pl?get=NAME,P1_001N&for=county%20(or%20part):*&in=state:48%20place:05000"))
# 2. QWI net job change variable
show("QWI FrmJbC", census("timeseries/qwi/sa?get=HirA,Emp,Sep,FrmJbC,FrmJbGn,FrmJbLs&for=county:005&in=state:24&time=2025-Q1&ownercode=A05&sex=0&agegrp=A00&industry=00"))
# 3. ZCTA ACS and the ZIP-county relationship file
show("ACS5 ZCTA 21204", census("2024/acs/acs5?get=NAME,B01003_001E,B19013_001E&for=zip%20code%20tabulation%20area:21204,21030,27601"))
body = get("https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_county20_natl.txt")
print("## ZCTA-county rel file: ", len(body), body[:400].replace("\n", " | "))
print("   21204 rows:", [l for l in body.splitlines() if l.startswith("21204|") or l.startswith("21030|")][:6], "\n")
# 4. college enrollment variables and CBP/BDS vintages
show("ACS1 B14007 balt co", census("2024/acs/acs1?get=NAME,B14007_017E,B14007_018E,B01003_001E&for=county:005&in=state:24"))
show("ACS5 B14007 college park", census("2024/acs/acs5?get=NAME,B14007_017E,B14007_018E,B01003_001E&for=place:18750&in=state:24"))
for y in (2024, 2025):
    show(f"CBP {y}", census(f"{y}/cbp?get=ESTAB&for=us:*&NAICS2017=00"), 200)
for y in (2024, 2025):
    show(f"BDS {y}", census(f"timeseries/bds?get=ESTABS_ENTRY_RATE&for=us:*&time={y}&NAICS=00"), 200)
# 5. official figures for spot checks
for sid in ("LAUCN240050000000003", "LAUMT241258000000003", "LAUCN371830000000003", "LAUMT484242000000003", "SMU24125800000000001", "LAUCN240010000000003"):
    pass
bls = get("https://api.bls.gov/publicAPI/v2/timeseries/data/", data=json.dumps({"seriesid": [
    "LAUCN240050000000003", "LAUMT241258000000003", "LAUCN371830000000003", "LAUMT481242000000003", "SMU24125800000000001",
    "LAUCN240010000000003", "SMU37395800000000001", "LAUMT423830000000003"], "startyear": "2025", "endyear": "2026",
    "registrationkey": os.environ.get("BLS_API_KEY", "")}).encode(), headers={"Content-type": "application/json"})
try:
    for s in json.loads(bls)["Results"]["series"]:
        print("BLS", s["seriesID"], [(d["year"], d["periodName"], d["value"]) for d in s["data"][:3]])
except Exception as e:
    show("BLS", bls)
print()
for path in ("2024/acs/acs1?get=NAME,B19013_001E,B01003_001E&for=county:005,003,027&in=state:24",
             "2024/acs/acs1?get=NAME,B19013_001E,B01003_001E&for=county:183&in=state:37",
             "2024/acs/acs1?get=NAME,B19013_001E,B01003_001E&for=metropolitan%20statistical%20area/micropolitan%20statistical%20area:12580,38300,39580,12420",
             "2024/acs/acs5?get=NAME,B19013_001E,B01003_001E,B25064_001E&for=place:78425,19125,01600&in=state:24",
             "2024/acs/acs5?get=NAME,B19013_001E,B01003_001E&for=county:001&in=state:24",
             "2024/pep/charv?get=NAME,POP&for=county:005,001&in=state:24&YEAR=2024"):
    show(path.split("?")[0] + " " + path.split("for=")[1][:40], census(path), 900)
for area in ("24005", "24001", "37183", "48453"):
    body = get(f"https://data.bls.gov/cew/data/api/2025/a/area/{area}.csv")
    rows = list(csv.DictReader(io.StringIO(body))) if not body.startswith("ERR") else []
    tot = [(r["annual_avg_emplvl"], r["avg_annual_pay"]) for r in rows if r["own_code"] == "0" and r["industry_code"] == "10"]
    print("QCEW 2025", area, tot)
for sid in ("MORTGAGE30US", "DGS10"):
    show("FRED " + sid, get(f"https://api.stlouisfed.org/fred/series/observations?series_id={sid}&file_type=json&sort_order=desc&limit=2&api_key={FK}"), 400)
