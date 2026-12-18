"""Maintenance probe: run the new Census-only ZIP main-county logic and ZIP Business Patterns. Keys never printed."""
import os, sys, pathlib, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import market_pull as M, more_sources as X, zips as Z
M.KEYS = M.load_keys(); M.CACHE = pathlib.Path(tempfile.mkdtemp())
zc = Z.zip_county()
for z in ("21030", "21204", "21093", "27601", "78701", "21502", "20852", "10001", "15222", "21401"):
    print(z, zc.get(z))
import collections
print("how", collections.Counter(v["how"] for v in zc.values()))
cbp = X.CBP(); cbp.load_zips()
class G: pass
for lvl, code in (("zcta", "21030"), ("zcta", "21204"), ("county", "24005"), ("us", "00000")):
    g = G(); g.level, g.code, g.label = lvl, code, code
    out = []
    def add(k, v, p, u, src=None): out.append((k, None if v is None else round(v, 2), p, (src or ("",))[0]))
    cbp.metrics(g, add, 50.0)
    print(lvl, code, out)
print("\n".join(l for l in M.LOG if "ZIP" in l or "Business" in l))
