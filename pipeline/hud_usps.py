"""HUD-USPS business address vacancy, from files you download by hand (a free HUD USER account is required).

Each quarter the Postal Service reports, for every census tract, how many business addresses it delivers to and
how many have had no mail collected for 90+ days (vacant). It is the closest free, nationwide proxy for commercial
vacancy. HUD only shares it with registered users, so the build can't download it: put the quarterly tract files in
pipeline/hud_usps/ (see README.md, "HUD-USPS vacancy data") and every refresh picks them up.

Accepted files: .csv, .txt, .dbf, or a .zip holding one of those. Column names are matched case-insensitively:
GEOID (11-digit tract), AMS_BUS (business addresses) and BUS_VAC (vacant business addresses). The quarter is read
from the file name (e.g. ..._2025Q3..., ..._202509..., ..._0925...).
"""
import csv
import io
import re
import struct
import zipfile
from pathlib import Path

import market_pull as M

DIR = Path(__file__).resolve().parent / "hud_usps"
PAGE = "https://www.huduser.gov/portal/datasets/usps.html"
SRC = "HUD-USPS vacancy data (business addresses)"
METRICS = {
    "bus_vac_rate": ("Vacant business addresses (no mail collected for 90+ days), share of all", "%", SRC, PAGE),
    "bus_vac_chg": ("Vacant business address share, change vs a year earlier", "pts", SRC, PAGE),
    "bus_addr": ("Business addresses the Postal Service delivers to", "count", SRC, PAGE),
}
BETTER = {"bus_vac_rate": -1, "bus_vac_chg": -1}
SECTION = ("Commercial vacancy proxy (HUD-USPS business addresses)", list(METRICS))
MIN_ADDR = 200  # fewer business addresses: one closed shop moves the rate by half a point or more


def register():
    M.METRICS.update(METRICS)


def _quarter(name):
    n = Path(name).stem
    m = re.search(r"(20\d\d)[ _-]?q([1-4])", n, re.I)
    if m:
        return f"{m.group(1)} Q{m.group(2)}"
    m = re.search(r"(20\d\d)(0[369]|12)(?!\d)", n)
    if m:
        return f"{m.group(1)} Q{int(m.group(2)) // 3}"
    m = re.search(r"(?<!\d)(0[369]|12)(\d\d)(?!\d)", n)
    if m:
        return f"20{m.group(2)} Q{int(m.group(1)) // 3}"
    return None


def _dbf_rows(b):
    n, hlen, rlen = struct.unpack("<xxxxIHH", b[:12])
    fields, pos = [], 32
    while b[pos] != 0x0D:
        name = b[pos:pos + 11].split(b"\0")[0].decode("latin-1")
        fields.append((name, b[pos + 16]))
        pos += 32
    for i in range(n):
        rec = b[hlen + i * rlen: hlen + (i + 1) * rlen]
        if not rec or rec[:1] == b"*":
            continue
        out, p = {}, 1
        for name, ln in fields:
            out[name] = rec[p:p + ln].decode("latin-1").strip()
            p += ln
        yield out


def _rows(name, data):
    if name.lower().endswith(".dbf"):
        return list(_dbf_rows(data))
    text = data.decode("utf-8-sig", "replace")
    delim = "|" if text[:2000].count("|") > text[:2000].count(",") else ","
    return list(csv.DictReader(io.StringIO(text), delimiter=delim))


class HudUsps:
    def __init__(self):
        self.q = {}  # quarter -> {county: [addresses, vacant]}
        self.tracts = 0
        if not DIR.exists():
            M.log(f"HUD-USPS: no folder {DIR.name}/ yet; business address vacancy is skipped (see README)")
            return
        for f in sorted(DIR.iterdir()):
            try:
                if f.suffix.lower() == ".zip":
                    with zipfile.ZipFile(f) as z:
                        for zi in z.namelist():
                            if zi.lower().endswith((".csv", ".txt", ".dbf")):
                                self._read(_quarter(zi) or _quarter(f.name), zi, z.read(zi))
                elif f.suffix.lower() in (".csv", ".txt", ".dbf"):
                    self._read(_quarter(f.name), f.name, f.read_bytes())
            except Exception as e:  # noqa: BLE001
                M.log(f"HUD-USPS: {f.name} could not be read: {e}")
        if self.q:
            M.log(f"HUD-USPS: {len(self.q)} quarters ({', '.join(sorted(self.q))}), {self.tracts} tract rows")
        else:
            M.log(f"HUD-USPS: no readable files in {DIR.name}/; business address vacancy is skipped (see README)")

    def _read(self, quarter, name, data):
        if not quarter:
            M.log(f"HUD-USPS: can't tell the quarter of {name}; rename it to include e.g. 2025Q3")
            return
        rows = _rows(name, data)
        if not rows:
            return
        cols = {c.lower(): c for c in rows[0]}
        g, a, v = cols.get("geoid") or cols.get("tract_id") or cols.get("tract"), cols.get("ams_bus"), cols.get("bus_vac")
        if not (g and a and v):
            M.log(f"HUD-USPS: {name} lacks GEOID / AMS_BUS / BUS_VAC columns; skipped")
            return
        by = self.q.setdefault(quarter, {})
        for r in rows:
            t = re.sub(r"\D", "", str(r.get(g) or "")).zfill(11)
            na, nv = M.num(r.get(a)), M.num(r.get(v))
            if len(t) != 11 or na is None or nv is None:
                continue
            c = by.setdefault(t[:5], [0, 0])
            c[0] += na
            c[1] += nv
            self.tracts += 1

    def metrics(self, g, add):
        if not self.q or g.level == "place":
            return
        counties = [g.code] if g.level == "county" else list(getattr(g, "counties", []) or []) if g.level == "cbsa" else None
        series = []
        for q in sorted(self.q):
            by = self.q[q]
            if counties is None:  # the US
                tot = [sum(x[0] for x in by.values()), sum(x[1] for x in by.values())]
            else:
                tot = [sum(by.get(c, [0, 0])[0] for c in counties), sum(by.get(c, [0, 0])[1] for c in counties)]
            if tot[0] >= MIN_ADDR:
                series.append((q, tot))
        if not series:
            return
        q, (na, nv) = series[-1]
        add("bus_addr", na, q, PAGE)
        add("bus_vac_rate", nv / na * 100, q, PAGE)
        y, qq = q.split(" ")
        prior = dict(series).get(f"{int(y) - 1} {qq}")
        if prior:
            add("bus_vac_chg", nv / na * 100 - prior[1] / prior[0] * 100, f"{int(y) - 1} {qq} to {q}", PAGE)
        M.ts_add(g, "Business address vacancy (HUD-USPS)", [(f"{s[:4]}-{int(s[-1]) * 3:02d}-01", t[1] / t[0] * 100) for s, t in series], "HUD-USPS")
