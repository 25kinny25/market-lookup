"""Maintenance probe: prints raw QCEW rows to check suppression handling. Output never published."""
import csv, io, urllib.request
UA = {"User-Agent": "market-lookup-probe/1.0"}
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=60) as r:
            return r.read().decode("utf-8", "replace")
    except Exception as e:
        return f"ERR {e}"
CODES = ["10", "1022", "1023", "1024", "31-33", "42", "48-49", "44-45", "1013", "1021", "62", "51", "52", "53", "54", "55", "56"]
for area in ["24005", "24019", "24001", "C1258"]:
    for y in [2014, 2015, 2016, 2019, 2024, 2025]:
        body = get(f"https://data.bls.gov/cew/data/api/{y}/a/area/{area}.csv")
        if body.startswith("ERR"):
            print(area, y, body[:120]); continue
        rows = list(csv.DictReader(io.StringIO(body)))
        out = []
        for r in rows:
            if r["own_code"] == "5" and r["industry_code"] in CODES or (r["own_code"] == "0" and r["industry_code"] == "10"):
                out.append(f'{r["own_code"]}/{r["industry_code"]}={r["annual_avg_emplvl"]}{"(N)" if r.get("disclosure_code","").strip()=="N" else ""}')
        print(area, y, len(rows), " ".join(out))
# industry file check for the same counties (what the build uses)
for y in [2015, 2019, 2025]:
    for code in ["1022", "42", "31_33"]:
        body = get(f"https://data.bls.gov/cew/data/api/{y}/a/industry/{code}.csv")
        rows = [r for r in csv.DictReader(io.StringIO(body)) if r.get("area_fips") in ("24005", "24019", "24001") and r.get("own_code") == "5"] if not body.startswith("ERR") else []
        print("IND", y, code, body[:60] if body.startswith("ERR") else [(r["area_fips"], r["annual_avg_emplvl"], r.get("disclosure_code")) for r in rows])
# rerun 1797603535
