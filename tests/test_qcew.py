"""(b) QCEW: a figure hidden by BLS is never filled with a partial group, and year-over-year change compares the same
counties in both years."""
import market_pull as M


def sums(total, private, ind, hidden=()):
    return {"total": total, "private": private, "pay": 50000, "estabs": 10, "federal": 0, "ind": dict(ind), "hidden": set(hidden)}


class Geo:
    level = "cbsa"
    label = "Test metro"
    counties = ["24005", "24027"]


OFFICE = [("Office-using", ["1022", "1023", "1024"])]


def run(monkeypatch, data, years=(2019, 2025)):
    # data: {(area, year): sums}; the metro's own file is missing, so the metro is built from its counties
    monkeypatch.setattr(M, "unit_sums", lambda area, y: (data.get((area, y)), ""))
    monkeypatch.setattr(M, "qcew_boundary_fix", lambda geo, area, y, d: d)
    return M.qcew_group_units(Geo(), "C1258", list(years), OFFICE)


def test_same_counties_every_year(monkeypatch):
    big = {"1022": 5000, "1023": 30000, "1024": 58000}
    data = {("24005", 2019): sums(400000, 330000, big), ("24005", 2025): sums(410000, 335000, {"1022": 4000, "1023": 24000, "1024": 53000}),
            ("24027", 2019): sums(200, 150, {"1022": 1, "1023": 5, "1024": 10}),
            ("24027", 2025): sums(210, 160, {"1022": 0, "1023": 6, "1024": 9}, hidden={"1022"})}
    r = run(monkeypatch, data)
    # the small county hides information jobs in 2025, so it is dropped from BOTH years
    assert r["dropped"] == ["24027"] and r["ok"] == ["24005"]
    assert r["values"] == [93000, 81000]
    assert round((r["values"][1] / r["values"][0] - 1) * 100, 1) == -12.9
    assert r["cover"] > M.MIN_COVER


def test_too_much_hidden_is_suppressed(monkeypatch):
    data = {("24005", y): sums(100, 80, {"1022": 1, "1023": 2, "1024": 3}, hidden={"1023"}) for y in (2019, 2025)}
    data.update({("24027", y): sums(5, 4, {"1022": 1, "1023": 1, "1024": 1}) for y in (2019, 2025)})
    r = run(monkeypatch, data)
    assert r["values"] is None and r["cover"] < M.MIN_COVER
    assert M.suppressed_note(r).startswith("Not reliable (suppressed data)")


def test_missing_county_file_is_not_guessed(monkeypatch):
    data = {("24005", y): sums(100, 80, {"1022": 1, "1023": 2, "1024": 3}) for y in (2019, 2025)}
    data[("24027", 2019)] = sums(5, 4, {"1022": 1, "1023": 1, "1024": 1})  # 2025 file missing
    assert run(monkeypatch, data) is None


def test_consistency_guard(monkeypatch):
    a = sums(100, 80, {"1022": 1, "1023": 2, "1024": 3})
    maps = [{"24005": a}, {"24005": a, "24027": a}]  # a county set that changed between years
    monkeypatch.setattr(M, "qcew_units", lambda geo, area, years: [("counties", maps)])
    before = M.QCEW_CHECK["inconsistent"]
    r = M.qcew_group_units(Geo(), "C1258", [2019, 2025], OFFICE)
    assert r["values"] is None and M.QCEW_CHECK["inconsistent"] == before + 1
