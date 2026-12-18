"""(c) ZIP to county: the main county is chosen by residents (not land area), the fallback is labelled, and informal
area names (Hunt Valley) open the right ZIP, county and town."""
import io
import json
import zipfile

import pytest

import market_pull as M
import zips as Z

HDR = {"TRACT": "GEOID_ZCTA5_20|GEOID_TRACT_20|NAMELSAD_TRACT_20|AREALAND_PART|AREALAND_TRACT_20",
       "COUNTY": "GEOID_ZCTA5_20|GEOID_COUNTY_20|NAMELSAD_COUNTY_20|AREALAND_PART|AREALAND_COUNTY_20",
       "PLACE": "GEOID_ZCTA5_20|GEOID_PLACE_20|NAMELSAD_PLACE_20|AREALAND_PART|AREALAND_PLACE_20"}


def rel(kind, rows):
    return (HDR[kind] + "\n" + "\n".join("|".join(map(str, r)) for r in rows) + "\n").encode()


@pytest.fixture
def cache(tmp_path, monkeypatch):
    c = tmp_path / "cache"
    c.mkdir()
    monkeypatch.setattr(M, "CACHE", c)
    # ZIP 21030: a dense tract in Baltimore County, and a big, nearly empty tract in Harford County
    (c / "zcta_tract_rel2020.txt").write_bytes(rel("TRACT", [
        ("21030", "24005408100", "Tract 4081", 2_000_000, 2_000_000),
        ("21030", "24025301100", "Tract 3011", 9_000_000, 30_000_000)]))
    (c / "zcta_county_rel2020.txt").write_bytes(rel("COUNTY", [
        ("21030", "24005", "Baltimore County", 2_000_000, 1),
        ("21030", "24025", "Harford County", 9_000_000, 1)]))
    # a small dense town and a large sparse one overlap the ZIP
    (c / "zcta_place_rel2020.txt").write_bytes(rel("PLACE", [
        ("21030", "2418250", "Cockeysville CDP", 1_500_000, 20_000_000),
        ("21030", "2499999", "Sparse CDP", 6_000_000, 6_000_000)]))
    monkeypatch.setattr(Z, "_place_pop", lambda: {"2418250": 24000, "2499999": 900})
    return c


def test_main_county_by_residents(cache, monkeypatch):
    monkeypatch.setattr(Z, "_tract_pop", lambda: {"24005408100": 6000, "24025301100": 3000})
    r = Z.zip_county()["21030"]
    # by land area Harford would win (9 vs 2 sq km); by residents Baltimore County does: 6,000 vs 3,000 x 9/30 = 900
    assert r["county"] == "24005" and r["share"] == 87 and r["how"] == "2020 Census population"
    assert r["others"] == [("24025", 13)]
    assert r["city"] == ("Cockeysville", "MD")


def test_land_area_fallback_is_labelled(cache, monkeypatch):
    monkeypatch.setattr(Z, "_tract_pop", lambda: {})
    r = Z.zip_county()["21030"]
    assert r["county"] == "24025" and r["how"].startswith("land area")


def test_hunt_valley_resolves(tmp_path, monkeypatch):
    c = tmp_path / "cache"
    c.mkdir()
    monkeypatch.setattr(M, "CACHE", c)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("DomesticNames_MD.txt", "feature_name|feature_class|state_numeric|county_numeric|prim_lat_dec|prim_long_dec\n"
                                            "Sparks|Populated Place|24|005|39.54|-76.65\n")
    (c / "gnis_domestic_names.zip").write_bytes(buf.getvalue())
    monkeypatch.setattr(Z, "_gaz", lambda kind: {"21030": (39.49, -76.66, "21030"), "21152": (39.54, -76.66, "21152")}
                        if kind == "zcta" else {"2418250": (39.48, -76.64, "Cockeysville CDP")})
    out = tmp_path / "alias"
    Z.aliases(set(), {"21030", "21031", "21152"}, {"place-2418250"}, out)
    a = json.loads((out / "h.json").read_text())["hunt valley|md"]
    assert a[0] == "21030" and a[1] == "county-24005" and a[3] == "Cockeysville CDP" and a[5] == ["21030", "21031"] and a[6] == 1
    s = json.loads((out / "s.json").read_text())["sparks|md"]  # an uncurated USGS name: nearest ZIP and its own county
    assert s[0] == "21152" and s[1] == "county-24005"
