"""Maintenance probe: Census ZCTA geographies and ZIP Business Patterns; FBI key presence. Keys never printed."""
import os, io, zipfile, urllib.request
CK = os.environ.get("CENSUS_API_KEY", "")
print("data.gov key set:", bool(os.environ.get("DATA_GOV_API_KEY")))
def get(u, raw=False):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "market-lookup-probe/1.0"}), timeout=180) as r:
            b = r.read(); return b if raw else b.decode("utf-8", "replace")
    except Exception as e:
        return f"ERR {str(e).replace(CK or '@@', 'KEY')[:200]}"
census = lambda path: get(f"https://api.census.gov/data/{path}" + (f"&key={CK}" if CK else "")).replace(CK or "@@", "KEY")
for tag, path in [
    ("DHC county(or part) in zcta", "2020/dec/dhc?get=P1_001N&for=county%20(or%20part):*&in=zip%20code%20tabulation%20area:21030"),
    ("DHC zcta in state county", "2020/dec/dhc?get=P1_001N&for=zip%20code%20tabulation%20area%20(or%20part):*&in=state:24%20county:005"),
    ("DHC zcta(or part) in state", "2020/dec/dhc?get=P1_001N&for=zip%20code%20tabulation%20area%20(or%20part):*&in=state:24"),
    ("PL zcta", "2020/dec/pl?get=P1_001N&for=zip%20code%20tabulation%20area:21030"),
    ("DHC geography list", "2020/dec/dhc/geography.json?"),
    ("CBP 2023 zip", "2023/cbp?get=ESTAB,NAICS2017,NAICS2017_LABEL,EMP&for=zip%20code:21030&NAICS2017=00,44-45,52,54,62,31-33,42,48-49,53,72"),
    ("CBP 2018 zip", "2018/cbp?get=ESTAB,NAICS2017,EMP&for=zip%20code:21030&NAICS2017=00,44-45,52,54,62"),
    ("CBP 2023 zip all", "2023/cbp?get=ESTAB&for=zip%20code:*&NAICS2017=00"),
    ("ZBP 2018 api", "2018/zbp?get=ESTAB&for=zipcode:21030&NAICS2017=00"),
]:
    b = census(path)
    if tag == "DHC geography list":
        import json
        try: print("## geos", [ (f["name"], f.get("requires"), f.get("wildcard")) for f in json.loads(b)["fips"] if "zip" in f["name"]])
        except Exception as e: print("## geos ERR", b[:300])
        continue
    print(f"## {tag}\n{b[:700]}\nrows: {b.count(chr(10))}\n", flush=True)
for u in ["https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_county20_natl.txt",
          "https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_place20_natl.txt"]:
    b = get(u)
    print("##", u, len(b)); lines = b.splitlines(); print(lines[0]); [print(l) for l in lines if "|21030|" in l or "|21204|" in l][:8]
