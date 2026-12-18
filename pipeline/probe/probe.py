"""Maintenance probe: checks Census API geographies. Output never published; keys never printed."""
import os, urllib.request
CK = os.environ.get("CENSUS_API_KEY", "")
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "market-lookup-probe/1.0"}), timeout=120) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:
        return f"ERR {str(e).replace(CK, 'KEY')[:200]}"
census = lambda path: get(f"https://api.census.gov/data/{path}" + (f"&key={CK}" if CK else "")).replace(CK or "@@", "KEY")
for tag, path in [
    ("PL list in", "2020/dec/pl?get=P1_001N&for=county%20(or%20part):*&in=state:37%20place:55000,19000,10740"),
    ("PL place-or-part under county", "2020/dec/pl?get=P1_001N&for=place%20(or%20part):*&in=state:37%20county:*"),
    ("PL place-or-part under county one", "2020/dec/pl?get=P1_001N&for=place%20(or%20part):*&in=state:37%20county:063"),
    ("PL cousub", "2020/dec/pl?get=P1_001N&for=place/remainder%20(or%20part):*&in=state:37%20county:063%20county%20subdivision:*"),
    ("ACS5 2019 zcta all in state", "2019/acs/acs5?get=B01003_001E&for=zip%20code%20tabulation%20area:*&in=state:24"),
    ("ACS5 2019 zcta state *", "2019/acs/acs5?get=B01003_001E&for=zip%20code%20tabulation%20area:*&in=state:*"),
]:
    b = census(path)
    print(f"## {tag}\n{b[:500]}\nrows: {b.count(chr(10))}\n", flush=True)
