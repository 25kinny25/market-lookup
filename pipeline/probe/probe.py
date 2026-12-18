"""Maintenance probe: raw QCEW annual counts for Baltimore County office-using supersectors (no key used)."""
import csv, io, urllib.request
for y in (2015, 2019, 2025):
    u = f"https://data.bls.gov/cew/data/api/{y}/a/area/24005.csv"
    try:
        b = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "market-lookup-probe/1.0"}), timeout=120).read().decode()
    except Exception as e:
        print(y, "ERR", e); continue
    tot = 0
    for r in csv.DictReader(io.StringIO(b)):
        if r["own_code"] == "5" and r["industry_code"] in ("1022", "1023", "1024", "10"):
            print(y, r["industry_code"], r["annual_avg_emplvl"], "disclosure=" + (r.get("disclosure_code") or "").strip())
