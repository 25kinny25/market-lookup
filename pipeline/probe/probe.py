"""Maintenance probe: FBI Crime Data Explorer API shape and limits; ZIP town labels. Keys never printed."""
import json, os, sys, pathlib, tempfile, urllib.request
K = os.environ.get("DATA_GOV_API_KEY", "")
print("data.gov key set:", bool(K))
B = "https://api.usa.gov/crime/fbi/cde"
def get(path):
    u = B + path + ("&" if "?" in path else "?") + "API_KEY=" + K
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "market-lookup/1.0"}), timeout=120) as r:
            h = {k: v for k, v in r.headers.items() if "ratelimit" in k.lower()}
            return r.status, h, r.read().decode("utf-8", "replace")
    except Exception as e:
        body = b""
        try: body = e.read()
        except Exception: pass
        return getattr(e, "code", 0), {}, body.decode("utf-8", "replace")[:300] + " " + str(e).replace(K or "@@", "KEY")[:200]
def show(tag, path, n=2500):
    s, h, b = get(path)
    print(f"## {tag} {path} -> {s} {h} len={len(b)}\n{b.replace(K or '@@','KEY')[:n]}\n", flush=True)
    return b
b = show("agencies MD", "/agency/byStateAbbr/MD", 1500)
try:
    d = json.loads(b)
    allag = [a for v in (d.values() if isinstance(d, dict) else [d]) for a in (v if isinstance(v, list) else [])] if not isinstance(d, list) else d
    print("agency count", len(allag)); print("keys", sorted(allag[0]) if allag else None)
    bc = [a for a in allag if "BALTIMORE" in json.dumps(a).upper()][:8]; print(json.dumps(bc)[:3000])
except Exception as e: print("parse", e)
show("agency summarized violent", "/summarized/agency/MDBPD0000/violent-crime?from=01-2023&to=12-2024", 5000)
show("agency summarized V", "/summarized/agency/MDBPD0000/V?from=01-2023&to=12-2023", 3000)
show("state summarized", "/summarized/state/MD/violent-crime?from=01-2023&to=12-2023", 2500)
show("national", "/summarized/national/violent-crime?from=01-2023&to=12-2023", 1500)
show("participation state", "/participation/state/MD?from=2023&to=2023", 1500)
show("estimate county?", "/estimate/county/24005/violent-crime?from=2023&to=2023", 600)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import market_pull as M, zips as Z
M.KEYS = M.load_keys(); M.CACHE = pathlib.Path(tempfile.mkdtemp())
zc = Z.zip_county()
for z in ("21030", "21204", "21093", "21401", "21403", "20852", "21031", "27601"):
    print(z, zc.get(z, {}).get("city"))
