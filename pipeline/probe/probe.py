"""Maintenance probe: FBI CDE API rate limit behaviour and agency payload. Keys never printed."""
import json, os, time, urllib.request
K = os.environ.get("DATA_GOV_API_KEY", "")
B = "https://api.usa.gov/crime/fbi/cde"
def get(path):
    u = B + path + ("&" if "?" in path else "?") + "API_KEY=" + K
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "market-lookup/1.0"}), timeout=120) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8", "replace")
    except Exception as e:
        return getattr(e, "code", 0), dict(getattr(e, "headers", {}) or {}), str(e).replace(K or "@@", "KEY")[:200]
t0 = time.time()
for i in range(25):
    s, h, b = get(f"/agency/byStateAbbr/{['DE','RI','VT','NH','WY'][i % 5]}")
    print(i, round(time.time() - t0, 1), s, {k: v for k, v in h.items() if "ratelimit" in k.lower() or k.lower() in ("retry-after", "age", "x-cache", "via")}, flush=True)
time.sleep(65)
s, h, b = get("/agency/byStateAbbr/DE"); print("after 65s", s, {k: v for k, v in h.items() if "ratelimit" in k.lower()})
# one agency, 6 years, both offenses, see population and month coverage
for off in ("violent-crime", "property-crime"):
    s, h, b = get(f"/summarized/agency/MD0030100/{off}?from=01-2019&to=12-2024")
    print(off, s, {k: v for k, v in h.items() if "ratelimit" in k.lower()})
    try:
        d = json.loads(b)
        print(" keys", list(d), list(d.get("populations", {})))
        for k, v in d.get("populations", {}).items(): print("  pop", k, {n: list(x.items())[:2] + list(x.items())[-1:] for n, x in v.items()})
        for k, v in d["offenses"]["actuals"].items(): print("  act", k, len(v), sum(v.values()))
        print(" tooltips", list(d.get("tooltips", {})))
    except Exception as e: print(" parse", e, b[:300])
