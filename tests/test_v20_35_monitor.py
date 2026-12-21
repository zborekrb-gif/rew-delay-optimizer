"""Public synthetic tests. The two optional user inputs stay outside the package."""

from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
from urllib.parse import urlparse, parse_qs

import numpy as np
import pytest

from rew_api_client import (
    REWApiClient,
    REWApiError,
    RAW_STATE_REQUIRED_FLAGS,
    read_snapshot,
    encode_float32_base64 as encode,
    stable_uuid,
    validate_selection,
    normalise_api_url,
)
from rew_project import new_project, fingerprint
from rew_workflow import run_task, _source
from rew_session_monitor import BASE_VERSION, Reader, Session
from rew_session_data import check_time_record, raw_issue
from rew_api_parity import DEFAULT_LIMITS


def summary(i, title=None):
    return {"uuid": f"uuid-{i}", "title": title or f"Pomiar {i}", "startFreq": 20.0, "endFreq": 250.0}


def response(level):
    return {
        "startFreq": 20.0,
        "freqStep": 1.0,
        "smoothing": "None",
        "magnitudes": encode([level] * 231),
        "phases": encode(np.linspace(-90, 25, 231)),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        srv = self.server
        path = urlparse(self.path).path
        srv.calls.append((self.command, self.path))
        code = 200
        if path == "/version":
            data = srv.version
        elif path == "/doc.json":
            data = srv.doc
        elif path == "/measurements":
            if srv.block is not None:
                srv.block.wait(2)
            data = srv.rows
            code = srv.code
            if code == 302:
                self.send_response(302)
                self.send_header("Location", "/moved")
                self.end_headers()
                return
        elif path.endswith("/smoothing-choices"):
            data = ["None", "1/3"]
        elif path.endswith("/frequency-response"):
            ident = path.split("/")[2]
            index = (
                int(ident) - 1
                if ident.isdigit()
                else next(i for i, row in enumerate(srv.rows) if row.get("uuid") == ident)
            )
            data = response(82 if srv.rows[index].get("title") == "R_MAIN" else 71)
            if srv.swap:
                srv.rows.reverse()
        elif path.endswith("/group-delay"):
            data = response(0.01)
            if "GD" in srv.missing:
                code = 503
        elif path.endswith("/impulse-response"):
            data = {
                "unit": "Percent",
                "timingReference": "Acoustic",
                "sampleRate": 48000.0,
                "sampleInterval": 1 / 48000,
                "startTime": -0.01,
                "data": encode([0.0, 0.1, 0.5, 0.1]),
            }
            if "IR" in srv.missing:
                code = 503
        elif path.split("/")[-1].isdigit():
            index = int(path.split("/")[-1])
            data = srv.rows[index - 1]
            if index == srv.bad_index:
                code = 503
        else:
            code, data = 404, {}
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def api():
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as srv:
        srv.url = "http://127.0.0.1:" + str(srv.server_port)
        srv.version = BASE_VERSION
        srv.rows = [summary(i, t) for i, t in enumerate(("L_MAIN", "L_SUB", "R_MAIN", "R_SUB"))]
        srv.calls = []
        srv.bad_index = srv.block = None
        srv.code = 200
        srv.missing = set()
        srv.swap = False
        srv.doc = {
            "paths": {
                k: {"get": {}}
                for k in [
                    "/version",
                    "/measurements",
                    "/measurements/{id}",
                    "/measurements/frequency-response/smoothing-choices",
                    "/measurements/{id}/frequency-response",
                    "/measurements/{id}/group-delay",
                    "/measurements/{id}/impulse-response",
                ]
            }
        }
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield srv
        finally:
            srv.shutdown()
            thread.join(2)
            assert all(m == "GET" and "/command" not in p for m, p in srv.calls)


def collect(reader):
    reader.worker.join(5)
    assert not reader.busy
    return reader.result()


def make_import(srv, path, **options):
    selected = REWApiClient(srv.url).list_measurements()
    args = dict(url=srv.url, version=BASE_VERSION, measurements=[asdict(m) for m in selected], **options)
    return run_task(new_project(), path, "api_import", args, lambda e: None)


def test_t1_empty_version_doc(api, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    api.version = {"message": BASE_VERSION}
    api.rows = []
    r = Reader()
    r.start("p", api.url, {})
    s, v, rows, error = collect(r)
    assert v == BASE_VERSION and rows == [] and not error
    s.accept(rows, v)
    assert "nie ma pomiarów" in s.summary()
    api.version = b"5.40 Beta 131 API 0.9.6"
    r.start("p", api.url, {}, s)
    assert collect(r)[3] is None
    del api.doc["paths"]["/measurements/{id}/impulse-response"]
    r.start("p", api.url, {}, s)
    assert "impulse-response" in str(collect(r)[3])


def test_t2_delta_resume_no_double_count(api, tmp_path):
    p = tmp_path / "s.json"
    s = Session("abc", api.url, p)
    client = REWApiClient(api.url)

    def accept():
        return s.accept(client.list_measurements(), BASE_VERSION)

    assert accept()[0] == ["Stan początkowy"] * 4
    api.rows += [summary(i) for i in range(4, 17)]
    assert accept()[0].count("Nowy w REW") == 13
    interval = p.stat().st_mtime_ns
    accept()
    assert p.stat().st_mtime_ns == interval
    api.rows.reverse()
    api.rows[0]["title"] = "Łącznie L + R"
    assert accept()[0][0] == "Zmieniony opis"
    assert "13" in s.summary()
    removed = api.rows.pop()
    assert len(accept()[1]) == 1
    assert not accept()[1]
    assert s.data["known"][removed["uuid"]]["status"] == "removed"
    saved = s.data["session"]
    s.stale("offline")
    s = Session("abc", api.url, p)
    assert s.data["session"] == saved
    api.rows.insert(2, removed)
    assert accept()[0][2] == "Powrócił"
    assert len(s.data["known"]) == 17
    assert sum(e[0] == "Nowy w REW" for h in s.data["history"] for e in h.get("events", [])) == 13
    assert not any("response" in p for _, p in api.calls)


@pytest.mark.parametrize("kind", ["missing", "dupe", "id", "same_title"])
@pytest.mark.parametrize("during", [False, True])
def test_t3_reorder_never_mixes_channels(api, tmp_path, kind, during):
    api.rows = [{"title": "L_MAIN"}, {"title": "R_MAIN"}]
    if kind in ("dupe", "same_title"):
        for r in api.rows:
            r["uuid"] = "same"
    if kind == "same_title":
        api.rows[1]["title"] = "L_MAIN"
    if kind == "id":
        for i, r in enumerate(api.rows):
            r["id"] = i + 1
    client = REWApiClient(api.url)
    selected = client.list_measurements()[:1]
    assert stable_uuid(selected[0]) is None
    if not during:
        api.rows.reverse()
    api.swap = during
    with pytest.raises(REWApiError):
        client.create_snapshot(selected, tmp_path / "bad")
    assert not list(tmp_path.iterdir())


def test_t3_ordinary_reorder_selection_and_manual_unambiguous_index(api, tmp_path):
    c = REWApiClient(api.url)
    original = c.list_measurements()[0]
    api.rows.reverse()
    assert validate_selection([original], c.list_measurements())[0].list_index == 4
    api.rows = [{"title": "R_MAIN"}, {"title": "L_MAIN"}]
    assert c.create_snapshot(c.list_measurements()[:1], tmp_path / "good").is_file()
    api.rows = [{"uuid": "x", "title": "L"}, {"uuid": "x", "title": "R"}]
    s = Session("p", api.url, tmp_path / "state")
    s.accept(c.list_measurements(), BASE_VERSION)
    api.rows.pop()
    assert s.accept(c.list_measurements(), BASE_VERSION)[0] == ["Sprawdź przypisanie"]


@pytest.mark.parametrize(
    "payload",
    [
        {"measurements": {}},
        [{}],
        None,
        [None],
        {"measurements": [], "total": 4},
        {"error": "bad"},
        {"partial": True, "measurements": [summary(0)]},
        b'{"a":1,"a":2}',
        b"{bad",
        {"2": summary(0)},
    ],
)
def test_t4_malformed_does_not_become_empty(api, payload):
    api.rows = payload
    with pytest.raises(REWApiError):
        REWApiClient(api.url).list_measurements()


def test_t4_details_are_required(api):
    api.rows = [summary(0), "second"]
    api.bad_index = 2
    client = REWApiClient(api.url)
    batch = client.read_list()
    assert batch.expected == 2 and len(batch.rows) == 1 and not batch.complete
    with pytest.raises(REWApiError, match="Niepełna"):
        client.list_measurements()


def test_t5_single_request_cancel_and_corruption(api, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    r = Reader()
    api.block = threading.Event()
    assert r.start("local", api.url, {})
    assert not r.start("second", api.url, {})
    r.cancel()
    api.block.set()
    assert collect(r) is None
    s = Session("local", api.url)
    s.accept([], BASE_VERSION)
    s.path.write_bytes(b"part")
    with pytest.raises(ValueError):
        Session("local", api.url)
    with pytest.raises(ValueError):
        s.stale("offline")
    assert s.path.read_bytes() == b"part"


@pytest.mark.parametrize("missing", [set(), {"IR"}, {"GD"}, {"IR", "GD"}])
def test_t6_separate_optional_fields(api, tmp_path, missing):
    api.missing = missing
    result = make_import(api, tmp_path)
    assert result["status"] == "ok"
    report = result["session_report"]
    assert report["frequency"] == "PASS" and len(report["traces"]) == 4
    assert all(
        (row[k] == "Pobrano z REW") == (k not in missing) for row in report["traces"] for k in ("IR", "GD")
    )
    assert not result["source"]["mapping_confirmed"]
    assert (tmp_path / "kontrola.md").is_file()
    assert all("ppo" not in parse_qs(urlparse(p).query) for _, p in api.calls)
    assert all("smoothing=None" in p for _, p in api.calls if p.split("?")[0].endswith("frequency-response"))
    s = Session("proj", api.url, tmp_path / "session.json")
    s.accept([], BASE_VERSION)
    src = result["source"]
    s.imported(src, report)
    s.verify_imports({src["id"]: src})
    assert not s.warnings
    Path(src["path"]).write_text("different")
    s.verify_imports({src["id"]: src})
    assert s.warnings


def test_t6_broken_metadata_and_conflicting_error(api, tmp_path):
    r = make_import(api, tmp_path)
    rec = read_snapshot(r["source"]["path"])["measurements"][0]
    rec["impulseResponse"]["sampleRate"] = 24000
    rec["groupDelayError"] = "partial"
    assert all(check_time_record(rec)[k].startswith("Nie potwierdzono") for k in ["IR", "GD"])
    rec.pop("groupDelayError")
    rec["groupDelay"]["unit"] = "ms"
    assert "jednostka" in check_time_record(rec)["GD"]


def test_t7_raw_confirmation_and_project_binding(api, tmp_path):
    p = new_project()
    old = fingerprint(p)
    state = {k: True for k in RAW_STATE_REQUIRED_FLAGS}
    state.update(subGainDb=-6.0, mainGainDb=0.0, microphone="MLP")
    bad = make_import(api, tmp_path / "bad", state=dict(state, peqOff=False))
    assert bad["status"] == "needs_data"
    r = make_import(api, tmp_path / "diagnostic")
    assert r["status"] == "ok" and raw_issue(read_snapshot(r["source"]["path"]))
    ok = make_import(api, tmp_path / "raw", state=state)
    src = ok["source"]
    assert all(row["microphone"] == "MLP" for row in src["traces"])
    assert old == fingerprint(p)
    src.update(mapping_confirmed=True, stage="Bazowe", raw_confirmed=True)
    for row in src["traces"]:
        row["stage"] = "Bazowe"
    p["sources"].append(src)
    assert _source(p, "Bazowe") == src and old != fingerprint(p)
    p["gains"]["raw"]["R"] = -5.0
    with pytest.raises(ValueError, match="SUB"):
        _source(p, "Bazowe")


def test_t8_guard_real_file_blocks_before_comparison(api, tmp_path, private_legacy_mdat):
    r = make_import(api, tmp_path, mdat=str(private_legacy_mdat))
    assert r["status"] == "ok"
    parity = r["session_report"]["parity"]
    assert parity["status"] == "BLOCKED" and "Phase Truth Guard" in parity["reason"]
    assert "roles" not in parity
    assert read_snapshot(r["source"]["path"])["parityCheck"]["status"] == "BLOCKED"
    from rew_session_data import report_text
    from rew_presentation import ordinary, diagnostic
    from rew_workflow import run_task
    assert set(r["session_report"]["missing_sums"]) == {"L", "R"}
    p = new_project()
    p["sources"].append(r["source"])
    checked = run_task(p, tmp_path / "control", "check")
    assert "Phase Truth Guard" in diagnostic(p, checked)
    for text in (report_text(r["session_report"]), ordinary(p, checked), ordinary(p, r)):
        assert "wspólnego pomiaru kolumny i subwoofera dla lewej i prawej strony" in text
        assert "Phase Truth Guard" not in text and "BLOCKED" not in text


def test_t8_s4max_offline():
    path = os.getenv("REWDO_S4MAX_MDAT")
    if not path:
        pytest.skip("Optional private S4MAX archive")
    from rew_mdat import import_mdat_measurements

    p = import_mdat_measurements(path)
    assert p.phase_truth_status == "VERIFIED" and p.phase_metrics_allowed
    assert len(p.scan["measurements"]) == 13
    assert [s["sum_count"] for s in p.phase_truth_diagnostics["sides"]] == [3, 3]
    assert DEFAULT_LIMITS == {
        "splMedianAbsDb": 0.05,
        "splP95AbsDb": 0.2,
        "phaseMedianAbsDeg": 0.5,
        "phaseP95AbsDeg": 2.0,
    }


def test_t9_redirect_proxy_and_local_only(api, monkeypatch):
    for url in [
        "https://127.0.0.1:4735",
        "http://127.0.0.1:80",
        "http://192.168.10.1:4735",
        "http://me@localhost:4735",
    ]:
        with pytest.raises(ValueError):
            normalise_api_url(url)
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "")
    c = REWApiClient(api.url)
    assert len(c.list_measurements()) == 4
    with pytest.raises(REWApiError):
        c.get_json("/measurements/command")
    api.code = 302
    with pytest.raises(REWApiError):
        c.list_measurements()
    assert [p for _, p in api.calls] == ["/measurements", "/measurements"]


@pytest.mark.parametrize("delta,expected", [(0.0, "PASS"), (0.3, "FAIL")])
def test_t8_reference_arrays(api, tmp_path, monkeypatch, delta, expected):
    """Known reference vectors, independent of the snapshot decoder. No simulated archive is distributed."""
    from types import SimpleNamespace
    import rew_mdat

    original = rew_mdat.import_mdat_measurements
    ref = tmp_path / "reference.mdat"
    ref.write_bytes(b"fixture")

    def load(path, *args, **kwargs):
        if Path(path) != ref:
            return original(path, *args, **kwargs)
        roles = {}
        for name, value in (("L main", 71), ("L sub", 71), ("R main", 82), ("R sub", 71 + delta)):
            roles[name] = SimpleNamespace(
                freq=np.arange(20.0, 251.0),
                spl_db=np.full(231, float(value)),
                phase_deg=-90.0 + np.arange(231) * 0.5,
            )
        return SimpleNamespace(
            measurements_by_role=roles,
            phase_truth_status="STRUCTURAL_ONLY",
            phase_truth_source="test",
            phase_metrics_allowed=True,
        )

    monkeypatch.setattr(rew_mdat, "import_mdat_measurements", load)
    result = make_import(api, tmp_path, mdat=str(ref))
    parity = json.loads((tmp_path / "kontrola.json").read_text(encoding="utf-8"))["parity"]
    assert parity["status"] == expected and parity["phase"] == "STRUCTURAL_ONLY"
    assert len(parity["roles"]) == 4
    for role in parity["roles"]:
        assert role["points"] == 231 and role["rangeHz"] == [20, 250]
        assert role["splMaxAbsDb"] == pytest.approx(delta if role["role"] == "R sub" else 0)
        assert role["phaseMaxAbsDeg"] < 1e-5
    assert (result["status"] == "ok") == ("source" in result) == (expected == "PASS")
    assert (tmp_path / "source.rewapi.json").exists() == (expected == "PASS")
    assert ref.read_bytes() == b"fixture"


@pytest.mark.parametrize(
    "field,value", [("unit", "Hz"), ("windowed", True), ("normalised", True), ("timingReference", "None")]
)
def test_t6_untrusted_ir(api, tmp_path, field, value):
    r = make_import(api, tmp_path)
    rec = read_snapshot(r["source"]["path"])["measurements"][0]
    rec["impulseResponse"][field] = value
    rec["impulseInfo"][field] = value
    check = check_time_record(rec)
    assert check["IR"].startswith("Nie potwierdzono") and check["GD"] == "Pobrano z REW"


def test_t3_indices_do_not_disambiguate_identical_titles(api):
    api.rows = [{"id": 1, "title": "MAIN"}, {"id": 2, "title": "MAIN"}]
    rows = REWApiClient(api.url).list_measurements()
    with pytest.raises(REWApiError):
        validate_selection(rows[:1], rows)
    api.rows = [dict(summary(3), _rewdoSyntheticUUID=True)]
    assert stable_uuid(REWApiClient(api.url).list_measurements()[0]) is None


def test_dev2_empty_map_manual_and_poll(api, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    api.version = {"message": "5.40 Beta 130 API 0.9.5"}
    api.rows = {}
    batch = REWApiClient(api.url).read_list()
    assert batch.complete and batch.expected == 0 and batch.checked() == []
    reader = Reader()
    api.calls.clear()
    reader.start("empty", api.url, {})
    session, version, rows, error = collect(reader)
    assert error is None and rows == []
    session.accept(rows, version)
    reader.start("empty", api.url, {}, session, reconnect=False)
    assert collect(reader)[2:] == ([], None)
    assert api.calls == [("GET", "/version"), ("GET", "/measurements"), ("GET", "/measurements")]


@pytest.mark.parametrize("reply", ["5.40 Beta 131 API 0.9.5", "5.40 Beta 130 API 0.9.6", {}, "bad"])
def test_dev2_no_unknown_empty_map(api, reply):
    api.rows, api.version = {}, reply
    with pytest.raises(REWApiError):
        REWApiClient(api.url).list_measurements()


@pytest.mark.parametrize("bad", [{"data": {}}, {"result": {"measurements": {}}}, {"complete": False}, {"error": {}}])
def test_dev2_not_top_level(api, bad):
    api.rows = bad
    with pytest.raises(REWApiError):
        REWApiClient(api.url).list_measurements()


def test_dev2_changed_version_at_loss(api, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    r = Reader()
    r.start("loss", api.url, {})
    s, v, rows, err = collect(r)
    assert err is None and len(rows) == 4
    s.accept(rows, v)
    api.rows, api.version = {}, "5.40 Beta 131 API 0.9.7"
    r.start("loss", api.url, {}, s, reconnect=False)
    assert isinstance(collect(r)[3], REWApiError)
    assert len(s.data["rows"]) == 4
