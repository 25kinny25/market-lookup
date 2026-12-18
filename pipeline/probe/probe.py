"""Maintenance probe: ZIP Business Patterns by industry; tract relationship file; FBI key presence. Keys never printed."""
import os, urllib.request
CK = os.environ.get("CENSUS_API_KEY", "")
print("data.gov key set:", bool(os.environ.get("DATA_GOV_API_KEY")))
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "market-lookup-probe/1.0"}), timeout=180) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:
        return f"ERR {str(e).replace(CK or '@@', 'KEY')[:200]}"
census = lambda path: get(f"https://api.census.gov/data/{path}" + (f"&key={CK}" if CK else "")).replace(CK or "@@", "KEY")
for tag, path in [
    ("CBP 2023 zip 54 all", "2023/cbp?get=ESTAB&for=zip%20code:*&NAICS2017=54"),
    ("CBP 2023 zip 54 one", "2023/cbp?get=ESTAB&for=zip%20code:21030&NAICS2017=54"),
    ("CBP 2023 zip 00 one emp", "2023/cbp?get=ESTAB,EMP,PAYANN&for=zip%20code:21030&NAICS2017=00"),
    ("CBP 2023 zip 00 one", "2023/cbp?get=ESTAB&for=zip%20code:21030&NAICS2017=00"),
    ("CBP 2023 zip 62 one", "2023/cbp?get=ESTAB&for=zip%20code:21030&NAICS2017=62"),
    ("CBP 2023 zip variables", "2023/cbp/variables.json?"),
    ("ZBP 2018 54 all", "2018/zbp?get=ESTAB&for=zipcode:*&NAICS2017=54"),
    ("ZBP 2018 54 one", "2018/zbp?get=ESTAB&for=zipcode:21030&NAICS2017=54"),
    ("ZBP 2018 00 one emp", "2018/zbp?get=ESTAB,EMP&for=zipcode:21030&NAICS2017=00"),
    ("PL tracts state", "2020/dec/pl?get=P1_001N&for=tract:*&in=state:24%20county:*"),
]:
    b = census(path)
    if tag.endswith("variables"):
        import json
        try: print("## vars", sorted(json.loads(b)["variables"])[:80])
        except Exception: print("## vars ERR", b[:200])
        continue
    print(f"## {tag}\n{b[:500]}\nrows: {b.count(chr(10))}\n", flush=True)
b = get("https://www2.census.gov/geo/docs/maps-data/data/rel2020/zcta520/tab20_zcta520_tract20_natl.txt")
lines = b.splitlines(); print("## tract rel", len(b)); print(lines[0]); [print(l) for l in lines if l.split("|")[1:2] == ["21030"]][:10]
