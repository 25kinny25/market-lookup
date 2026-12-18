"""Maintenance probe: FBI Crime Data Explorer API shape and limits. Keys never printed."""
import json, os, urllib.request
K = os.environ.get("DATA_GOV_API_KEY", "")
print("key set:", bool(K), "len", len(K))
B = "https://api.usa.gov/crime/fbi/cde"
def get(path):
    u = B + path + ("&" if "?" in path else "?") + "API_KEY=" + K
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "market-lookup-probe/1.0"}), timeout=120) as r:
            h = {k: v for k, v in r.headers.items() if "ratelimit" in k.lower()}
            return r.status, h, r.read().decode("utf-8", "replace")
    except Exception as e:
        return getattr(e, "code", 0), {}, (getattr(e, "read", lambda: b"")() or b"").decode("utf-8", "replace")[:300] + str(e).replace(K or "@@", "KEY")[:200]
def show(tag, path, n=2500):
    s, h, b = get(path)
    print(f"## {tag} {path} -> {s} {h} len={len(b)}\n{b.replace(K or '@@','KEY')[:n]}\n", flush=True)
    return b
b = show("agencies MD", "/agency/byStateAbbr/MD", 3000)
try:
    d = json.loads(b); 
    allag = [a for v in (d.values() if isinstance(d, dict) else [d]) for a in (v if isinstance(v, list) else [])]
    print("agency count", len(allag)); print(json.dumps(allag[:2])[:1500])
    bc = [a for a in allag if "BALTIMORE" in json.dumps(a).upper()][:6]; print(json.dumps(bc)[:2500])
except Exception as e: print("parse", e)
show("agency summarized violent", "/summarized/agency/MDBPD0000/violent-crime?from=01-2019&to=12-2024&type=counts", 4000)
show("agency summarized V", "/summarized/agency/MDBPD0000/V?from=01-2019&to=12-2024", 4000)
show("agency summarized property", "/summarized/agency/MD0030000/property-crime?from=01-2023&to=12-2024", 3000)
show("state summarized", "/summarized/state/MD/violent-crime?from=01-2023&to=12-2023", 2000)
show("participation agency", "/LATEST/participation/agency/MDBPD0000?from=2019&to=2024", 1500)
show("participation state", "/participation/state/MD?from=2019&to=2024", 1500)
show("summarized county?", "/summarized/county/24005/violent-crime?from=01-2023&to=12-2023", 1000)
