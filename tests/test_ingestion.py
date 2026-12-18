"""(a) A failed or rate-limited source falls back to the last good copy, never to a blank or broken file."""
import io
import json
import os
import time
import urllib.error

import pytest

import market_pull as M
import national as N
import validate as V


@pytest.fixture(autouse=True)
def tmp_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(M, "HEALTH", {"hosts": {}, "files": {}})
    monkeypatch.setattr(M.time, "sleep", lambda s: None)  # no real waiting in tests
    yield


def _boom(*a, **k):
    raise RuntimeError("request failed: upstream down")


def test_refresh_failure_uses_older_copy(monkeypatch):
    M.CACHE.mkdir()
    p = M.CACHE / "x.csv"
    p.write_bytes(b"old")
    old = time.time() - 40 * 86400  # past its 30-day limit, so a fresh download is attempted
    os.utime(p, (old, old))
    monkeypatch.setattr(M, "http", _boom)
    assert M.cached("https://example.gov/x.csv", "x.csv", 30) == b"old"
    assert M.HEALTH["files"]["x.csv"]["status"] == "cached"


def test_failure_with_no_copy_raises_and_is_recorded(monkeypatch):
    monkeypatch.setattr(M, "http", _boom)
    with pytest.raises(RuntimeError):
        M.cached("https://example.gov/y.csv", "y.csv", 30)
    assert M.HEALTH["files"]["y.csv"]["status"] == "failed"
    assert not (M.CACHE / "y.csv").exists()  # nothing half-written


def test_unchanged_answer_reuses_copy_with_etag(monkeypatch):
    M.CACHE.mkdir()
    p = M.CACHE / "z.csv"
    p.write_bytes(b"same")
    (M.CACHE / "z.csv.etag").write_text('"abc"')
    old = time.time() - 2 * 86400
    os.utime(p, (old, old))
    seen = {}

    def fake(url, headers=None, tries=5, **k):
        seen.update(headers or {})
        return 304, b""
    monkeypatch.setattr(M, "http", fake)
    assert M.cached("https://example.gov/z.csv", "z.csv", 30) == b"same"
    assert seen.get("If-None-Match") == '"abc"' and "If-Modified-Since" in seen
    assert M.HEALTH["files"]["z.csv"]["status"] == "unchanged"


def test_rate_limit_is_counted_and_retried(monkeypatch):
    calls = []

    class Resp(io.BytesIO):
        status = 200
        headers = {"ETag": '"v2"'}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=0):
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"Retry-After": "1"}, None)
        return Resp(b"ok")
    monkeypatch.setattr(M.urllib.request, "urlopen", fake_urlopen)
    assert M.http("https://api.example.gov/a") == (200, b"ok")
    h = M.HEALTH["hosts"]["api.example.gov"]
    assert h["rate_limited"] == 1 and h["retried"] == 1 and h["ok"] == 1


def _doc(lid, metrics, built="2026-12-14 09:30", **extra):
    return dict({"id": lid, "name": lid, "level": "county", "metrics": metrics, "built": built}, **extra)


def test_carry_over_keeps_last_good_figure(tmp_path, monkeypatch):
    lg = tmp_path / "lastgood" / "loc"
    lg.mkdir(parents=True)
    k = "unemp"
    old = {k: {"value": 4.1, "period": "Oct 2026", "source": M.METRICS[k][2], "page": ""},
           "office_jobs_g5": {"value": -13.7, "period": "2025", "source": "BLS QCEW", "page": ""}}
    (lg / "county-24005.json").write_text(json.dumps(_doc("county-24005", old)))
    monkeypatch.setattr(N, "LASTGOOD", tmp_path / "lastgood")
    monkeypatch.setattr(N, "CARRIED", {})
    new = _doc("county-24005", {}, suppressed={"office_jobs_g5": "Not reliable (suppressed data)"})
    assert N.carry_over(new) == 1
    assert new["metrics"][k]["status"] == "cached" and new["metrics"][k]["cached_since"] == "2026-12-14 09:30"
    assert "office_jobs_g5" not in new["metrics"]  # suppressed now: never revived from an old build


def test_carry_over_stops_after_limit(tmp_path, monkeypatch):
    lg = tmp_path / "lastgood" / "loc"
    lg.mkdir(parents=True)
    old = {"unemp": {"value": 4.1, "period": "Oct 2026", "source": M.METRICS["unemp"][2], "page": "",
                     "status": "cached", "cached_since": "2026-09-01 09:30"}}
    (lg / "county-1.json").write_text(json.dumps(_doc("county-1", old)))
    monkeypatch.setattr(N, "LASTGOOD", tmp_path / "lastgood")
    new = _doc("county-1", {})
    assert N.carry_over(new) == 0 and not new["metrics"]


def test_validation_blocks_corrupt_or_incomplete_data(tmp_path):
    d = tmp_path / "data"
    (d / "loc").mkdir(parents=True)
    (d / "loc" / "county-1.json").write_text('{"id": "county-1", "name": "X", "level": "county", "metrics": {')
    errs, _, _ = V.check(d, None, full=False)
    assert any("not valid JSON" in e for e in errs)
    assert any("meta.json is missing" in e for e in errs)


def test_validation_passes_well_formed_partial_build(tmp_path):
    d = tmp_path / "data"
    (d / "loc").mkdir(parents=True)
    (d / "loc" / "county-1.json").write_text(json.dumps(_doc("county-1", {"unemp": {"value": 4.0, "period": "2026", "source": "BLS"}})))
    (d / "meta.json").write_text(json.dumps({"built": "x", "metrics": {"unemp": {"label": "U", "source": "BLS"}},
                                             "sections": [], "lenses": {}, "blind_spots": []}))
    (d / "sources.json").write_text(json.dumps({"sources": [{"id": "bls", "name": "BLS", "url": "https://bls.gov",
                                                             "licence": "public domain", "status": "ok"}]}))
    (d / "build_health.json").write_text(json.dumps({"built": "x", "sources": {}}))
    errs, _, _ = V.check(d, None, full=False)
    assert errs == []
    (d / "loc" / "x.json").write_text(json.dumps({"q": "registrationkey=abcdef1234567890abcd"}))
    errs, _, _ = V.check(d, None, full=False)
    assert any("API key" in e for e in errs)


def test_manifest_is_complete():
    man = json.loads((N.HERE / "sources.json").read_text())
    ids = [s["id"] for s in man["sources"]]
    assert len(ids) == len(set(ids))
    for s in man["sources"]:
        for k in ("id", "name", "publisher", "url", "licence", "redistribution", "gate", "hosts", "steps"):
            assert k in s, (s["id"], k)
    known = {"population", "ACS", "QCEW", "BLS", "permits", "HUD", "BEA", "FRED", "Zillow", "Redfin", "Apartment List", "GSA",
             "FBI", "BDS", "CBP", "QWI", "IRS", "USAspending", "FEMA", "CMBS", "property records"}
    for s in man["sources"]:
        assert set(s["steps"]) <= known, s["id"]


def test_company_feeds_off_by_default(monkeypatch):
    import market_sources as S
    monkeypatch.delenv("COMPANY_SOURCES", raising=False)
    assert S.enabled_set() == {"zillow", "redfin", "apartmentlist"}
    monkeypatch.setenv("COMPANY_SOURCES", "off")
    assert S.enabled_set() == set()
