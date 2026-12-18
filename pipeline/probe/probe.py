"""Maintenance probe: checks HUD bulk file links (no API token used). Output never published."""
import io, re, zipfile, urllib.request
import openpyxl
UA = {"User-Agent": "Mozilla/5.0 market-lookup-probe/1.0"}
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=180) as r:
            return r.status, r.read()
    except Exception as e:
        return getattr(e, "code", 0), str(e)[:200].encode()
def links(page, pat):
    s, b = get(page)
    print(f"## page {page} -> {s} {len(b)}", flush=True)
    hs = sorted(set(re.findall(r'href="([^"]+)"', b.decode("utf-8", "replace"))))
    for h in hs:
        if re.search(pat, h, re.I): print("  ", h)
def xlsx(u, key):
    s, b = get(u); print(f"## {u} -> {s} {len(b)}", flush=True)
    if s != 200: return
    try:
        wb = openpyxl.load_workbook(io.BytesIO(b), read_only=True)
        for ws in wb.worksheets[:2]:
            rows = ws.iter_rows(values_only=True)
            hdr = next(rows); print("  sheet", ws.title, "cols:", hdr)
            n = 0
            for r in rows:
                n += 1
                if key in " ".join(str(x) for x in r if x is not None): print("   ", r)
            print("   rows", n)
    except Exception as e: print("  ERR", e)
def zipped(u, key):
    s, b = get(u); print(f"## {u} -> {s} {len(b)}", flush=True)
    if s != 200: return
    try:
        z = zipfile.ZipFile(io.BytesIO(b))
        for n in z.namelist()[:40]:
            print("  ", n, z.getinfo(n).file_size)
        for n in z.namelist():
            if n.lower().endswith(".csv") and re.search(r"Table(1|7|8)\.csv$", n, re.I):
                t = z.read(n).decode("latin-1").splitlines()
                print("  ==", n, t[0][:1500]); [print("   ", l[:1500]) for l in t if key in l][:2]
            if re.search(r"dictionary", n, re.I): pass
    except Exception as e: print("  ERR", e)
links("https://www.huduser.gov/portal/datasets/cp.html", r"chas|cp/|\.zip")
links("https://www.huduser.gov/portal/datasets/assthsg.html", r"picture|\.xlsx|\.zip|\.csv")
links("https://www.huduser.gov/portal/datasets/il.html", r"il21|il20|Section8")
xlsx("https://www.huduser.gov/portal/datasets/il/il26/Section8-FY26.xlsx", "Baltimore County")
xlsx("https://www.huduser.gov/portal/datasets/il/il21/Section8-FY21.xlsx", "Baltimore County")
for y in ("2019thru2023", "2018thru2022"):
    zipped(f"https://www.huduser.gov/portal/datasets/cp/{y}-050-csv.zip", "Baltimore County")
