"""Checks the built site/data before it is published. Any failure stops the workflow before the Pages upload, so the
previous good site stays live. Run: python pipeline/validate.py [site/data] [previous site/data for size checks]

Checks: every JSON file parses; meta.json, sources.json and build_health.json have their required parts; every page
has an id, a name and well-formed figures (a number, a period and a source); a figure carried from an earlier build
says so; there are no fewer pages of each kind than a floor (and no fewer than 90% of the previous build); the US
page exists; informal place names resolve (Hunt Valley, MD -> ZIP 21030); no API key pattern appears anywhere.
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FLOORS = {"county": 3000, "cbsa": 900, "zcta": 10000, "place": 1000}  # a full national build has well over these
KEY_PAT = re.compile(r"(registrationkey|api_key|apikey|UserID|token)=(?!YOUR_KEY)[A-Za-z0-9]{12,}", re.I)
ALIASES = [("hunt valley", "md", "21030")]  # informal area -> ZIP it must open


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def check(data, prev=None, full=True):
    errs, warns = [], []
    counts = {}
    if not data.exists():
        return [f"{data} does not exist"], warns, counts
    for p in sorted(data.rglob("*.json")):
        try:
            doc = load(p)
        except (OSError, ValueError) as e:
            errs.append(f"{p.relative_to(data)}: not valid JSON ({e})")
            continue
        text = p.read_text(encoding="utf-8")
        if KEY_PAT.search(text):
            errs.append(f"{p.relative_to(data)}: looks like it contains an API key")
        if p.parent.name == "loc":
            for k in ("id", "name", "level", "metrics"):
                if k not in doc:
                    errs.append(f"loc/{p.name}: missing '{k}'")
            counts[doc.get("level")] = counts.get(doc.get("level"), 0) + 1
            for mk, v in (doc.get("metrics") or {}).items():
                if not isinstance(v.get("value"), (int, float)) or not v.get("source") or "period" not in v:
                    errs.append(f"loc/{p.name}: figure '{mk}' is malformed")
                    break
                if v.get("status") == "cached" and not v.get("cached_since"):
                    errs.append(f"loc/{p.name}: cached figure '{mk}' has no date")
                    break
            if doc.get("level") == "zcta" and not (doc.get("geo_basis") or {}).get("county"):
                errs.append(f"loc/{p.name}: ZIP page has no county basis")
    meta = data / "meta.json"
    if not meta.exists():
        errs.append("meta.json is missing")
    else:
        m = load(meta)
        for k in ("built", "metrics", "sections", "lenses", "blind_spots"):
            if k not in m:
                errs.append(f"meta.json: missing '{k}'")
        for k, v in (m.get("metrics") or {}).items():
            if not v.get("label") or not v.get("source"):
                errs.append(f"meta.json: metric '{k}' has no label or source")
    for name, need in (("sources.json", ("sources",)), ("build_health.json", ("sources", "built"))):
        f = data / name
        if not f.exists():
            errs.append(f"{name} is missing")
            continue
        d = load(f)
        for k in need:
            if k not in d:
                errs.append(f"{name}: missing '{k}'")
    src = data / "sources.json"
    if src.exists():
        for s in load(src).get("sources", []):
            for k in ("id", "name", "url", "licence", "status"):
                if not s.get(k):
                    errs.append(f"sources.json: source {s.get('id')} has no '{k}'")
    health = data / "build_health.json"
    if health.exists():
        h = load(health)
        failed = [k for k, v in h.get("sources", {}).items() if v.get("status") == "failed"]
        if failed:
            warns.append("sources that failed with nothing to fall back on: " + ", ".join(failed))
        q = h.get("qcew_consistency") or {}
        if q.get("inconsistent"):
            warns.append(f"QCEW: {q['inconsistent']} of {q.get('groups')} comparisons skipped (counties differ between years)")
    if full:
        if not (data / "loc" / "us.json").exists():
            errs.append("loc/us.json (the US page) is missing")
        for lvl, floor in FLOORS.items():
            have = counts.get(lvl, 0)
            need = floor
            if prev and prev.exists():
                before = sum(1 for p in (prev / "loc").glob(f"{lvl}-*.json"))
                need = max(floor, int(before * 0.9))
            if have < need:
                errs.append(f"only {have} {lvl} pages (need at least {need})")
        for name, st, z in ALIASES:
            f = data / "alias" / f"{name[0]}.json"
            if not f.exists():
                errs.append(f"alias/{name[0]}.json is missing")
                continue
            rec = load(f).get(f"{name}|{st}")
            if not rec or z not in json.dumps(rec):
                errs.append(f"'{name}, {st.upper()}' does not resolve to ZIP {z}")
    return errs, warns, counts


def main():
    data = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "site" / "data"
    prev = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "lastgood"
    full = "--partial" not in sys.argv
    errs, warns, counts = check(data, prev, full)
    print("Pages:", ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda x: str(x[0]))))
    for w in warns:
        print("WARNING:", w)
    for e in errs[:50]:
        print("ERROR:", e)
    if errs:
        print(f"{len(errs)} problem(s): not publishing; the previous site stays live.")
        sys.exit(1)
    print("Site data checks passed.")


if __name__ == "__main__":
    main()
