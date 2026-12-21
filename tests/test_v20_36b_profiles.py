"""2B. Potwierdzenia wyłącznie dla danych syntetycznych."""

import os
from copy import deepcopy
from pathlib import Path
import pytest
import rew_session_plan as plan
import rew_plan_profiles as pr
import rew_plan_store as db
from rew_project import new_project, put_measurement_preset
from rew_api_client import RAW_STATE_REQUIRED_FLAGS, REWApiClient
from rew_session_monitor import BASE_VERSION, Session
from rew_workflow import _source
from test_v20_35_monitor import api as fake_rew, summary

api = fake_rew


def system():
    project = new_project()
    for name, value in [("raw", -6.0), ("listening", 0.0)]:
        project["gains"][name].update(L=value, R=value, origin="test")
    return project


def state(mic="MLP"):
    return dict.fromkeys(RAW_STATE_REQUIRED_FLAGS, True) | dict(
        schemaVersion=1, microphone=mic, mainGainDb=0.0, subGainDb=-6.0
    )


def make(project, mode=pr.RAW, three=False, stage="Po Dirac", **opts):
    a = b = ""
    if mode != pr.RAW:
        a = put_measurement_preset(project, "A")["key"]
        b = put_measurement_preset(project, "B")["key"]
    return plan.new_plan(
        project,
        "test.json",
        a,
        stage,
        ["MLP", "Lewa", "Prawa"] if three else ["MLP"],
        "test",
        "Acoustic",
        "test",
        mode=mode,
        key_b=b,
        **opts,
    )


@pytest.mark.parametrize(
    "mode,three,opts,count",
    [
        (pr.RAW, False, dict(n=2), 8),
        (pr.RAW, False, {}, 10),
        (pr.RAW, False, dict(stereo=True), 13),
        (pr.RAW, False, dict(bridge=True), 12),
        (pr.RAW, True, dict(bridge=True, design="P2"), 32),
        (pr.AB, False, {}, 6),
        (pr.AB, True, {}, 18),
        (pr.TIME, False, {}, 12),
        (pr.TIME, True, {}, 36),
    ],
)
def test_queue(mode, three, opts, count, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    p = make(system(), mode, three, **opts)
    assert plan.counts(p) == (0, count, 0)
    if three and mode == pr.RAW:
        assert list(pr.blocks(p)) == ["P1/RAW", "P2/RAW", "P2/GAIN", "P3/RAW"]
        assert len(pr.eligible(p)) == 12 and all(s["mic_id"] == "P2" for s in pr.eligible(p))
    if mode != pr.RAW:
        for group in pr.blocks(p).values():
            assert [s["role"] for s in group] == ["L sum", "R sum", "L+R"] * (4 if mode == pr.TIME else 2)
            assert [s["preset"] for s in group] == [p["key"]] * (len(group) - 3) + [p["key_b"]] * 3
    store = db.Store(p["project_id"], p["plan_id"])
    try:
        store.save(p)
        assert store.load() == p
        store.write_report(p)
    finally:
        store.close()
    p["steps"][p["current"]]["repeat"] = 2
    with pytest.raises(ValueError):
        plan.verify_structure(p)


def test_invalid():
    project = system()
    for kw in [dict(n=1), dict(n=True), dict(design="P2"), dict(mode=pr.AB, stage="Przed Dirac")]:
        with pytest.raises(ValueError):
            make(project, **kw)
    p = make(project, pr.TIME, stage="Przed Dirac")
    with pytest.raises(ValueError):
        plan.new_plan(
            project, "t", p["key"], "Po Dirac", ["MLP"], "a", "b", "c", mode=pr.AB, key_b=p["key"]
        )
    project["configurations"] = [c for c in project["configurations"] if c["key"] != p["key_b"]]
    with pytest.raises(ValueError):
        db.checked_config(p, project)


@pytest.mark.parametrize("flag", RAW_STATE_REQUIRED_FLAGS)
def test_missing(flag):
    project = system()
    s = next(iter(make(project)["steps"].values()))
    st = state()
    del st[flag]
    with pytest.raises(ValueError, match=flag):
        pr.check_state(s, st, project)


def test_conditions():
    project = system()
    p = make(project, bridge=True)
    s = p["steps"][p["current"]]
    for bad in [
        dict(mainGainDb=float("inf")),
        dict(subGainDb=-5),
        dict(microphone="Bok"),
        dict(subGainDb=True),
    ]:
        with pytest.raises(ValueError):
            pr.check_state(s, state() | bad, project)
    g = p["steps"]["P1/GAIN/L sum"]
    with pytest.raises(ValueError):
        pr.bridge_state(g, project, False)
    with pytest.raises(ValueError):
        pr.check_state(g, pr.bridge_state(g, project, True) | dict(microphone="Bok"), project)
    for bad in [dict(L=None), dict(R=-3), dict(origin="")]:
        other = deepcopy(project)
        other["gains"]["raw"].update(bad)
        with pytest.raises(ValueError):
            pr.check_state(s, state(), other)


def simulate(api, project, p, folder):
    api.rows = [
        summary(i, s["role"].replace(" ", "_").replace("L+R", "LR_SUM") + "_" + str(i))
        for i, s in enumerate(p["steps"].values())
    ]
    session = Session(project["id"], api.url)
    rows = REWApiClient(api.url).list_measurements()
    session.accept(rows, BASE_VERSION)
    codes = list(p["steps"])

    def record(start, end, conditions=None, together=False):
        for i in range(start, end):
            plan.assign(p, codes[i], plan.api_item(rows[i], session), plan.ORIGINS[0], True, "synthetic")
        db.start_capture(p, codes[start], conditions, together)
        db.capture(p, project, folder, rows, session.data, lambda e: None, lambda: False)

    return record


def test_raw_transfer(api, tmp_path):
    project = system()
    p = make(project, n=2, bridge=True)
    record = simulate(api, project, p, tmp_path)
    record(0, 8, state())
    assert plan.counts(p) == (8, 10, 0)
    with pytest.raises(ValueError):
        db.prepare_transfer(deepcopy(p), project)
    record(8, 10, pr.bridge_state(p["steps"][p["current"]], project, True))
    assert plan.counts(p) == (10, 10, 0)
    assert "SUB -6" in plan.report(p)
    other = deepcopy(project)
    other["sources"] = [dict(stage="Bazowe", sha256="other")]
    with pytest.raises(ValueError, match="inny plik"):
        pr.check_transfer(p, other)
    updated, lines = db.prepare_transfer(p, project)
    assert not project["sources"] and len(lines) == 10
    assert _source(updated, "Bazowe")["raw_confirmed"]
    assert _source(updated, pr.BRIDGE)["session_confirmed"]
    assert _source(updated, "Bazowe")["session_confirmed"]
    assert db.prepare_transfer(p, updated)[0] == updated
    revoked = deepcopy(updated)
    _source(revoked, "Bazowe")["session_confirmed"] = False
    with pytest.raises(ValueError):
        db.prepare_transfer(deepcopy(p), revoked)
    updated["gains"]["raw"]["L"] = -4
    db.recheck(p, updated)
    assert plan.counts(p)[0] == 0


def test_diagnostic(api, tmp_path):
    project = system()
    p = make(project, n=2)
    simulate(api, project, p, tmp_path)(0, 8)
    assert plan.counts(p) == (0, 8, 0)
    assert all(s["issue"].startswith("Diagnostyka") for s in p["steps"].values())
    with pytest.raises(ValueError):
        db.prepare_transfer(p, project)


def test_split(api, tmp_path):
    project = system()
    p = make(project, pr.AB)
    record = simulate(api, project, p, tmp_path)
    record(0, 3)
    with pytest.raises(ValueError):
        db.prepare_transfer(deepcopy(p), project)
    record(3, 6)
    with pytest.raises(ValueError, match="kilku plikach"):
        db.prepare_transfer(deepcopy(p), project)
    record(0, 0, together=True)
    u, _ = db.prepare_transfer(p, project)
    assert len(u["sources"]) == 1
    assert [t["preset"] for t in u["sources"][0]["traces"]] == [p["key"]] * 3 + [p["key_b"]] * 3


def test_time_pipeline(tmp_path):
    from test_stage3_project_time import project_for
    from rew_project_time import compare_time

    project, args = project_for(tmp_path, state=False)
    manual = compare_time(project, **args)["time_analysis"]
    source = project["sources"].pop()
    p = plan.new_plan(
        project,
        tmp_path / "t",
        args["config_a"],
        "Po Dirac",
        ["MLP"],
        "a",
        "b",
        "c",
        mode=pr.TIME,
        key_b=args["config_b"],
    )
    rows = db.inspect_file(source["path"], project)[1]
    for code, item in zip(p["steps"], rows, strict=True):
        plan.assign(p, code, item, plan.ORIGINS[0], True, "synthetic")
    db.start_capture(p, p["current"])
    db.capture(p, project, tmp_path, [], None, lambda e: None, lambda: False)
    updated, _ = db.prepare_transfer(p, project)
    args["source_id"] = updated["sources"][0]["id"]
    actual = compare_time(updated, **args)["time_analysis"]
    assert len(actual["bindings"]) == 12 and len(actual["bands"]) == 60
    assert actual["verdict"] == manual["verdict"] and actual["bands"] == manual["bands"]


def test_private_bridge():
    from rew_gain_bridge import analyze_gain_bridge

    if not (os.getenv("REWDO_BRIDGE_MDAT") and os.getenv("REWDO_S4MAX_MDAT")):
        pytest.skip("Private archives")
    bridge = Path(os.environ["REWDO_BRIDGE_MDAT"])
    rows = db.inspect_file(bridge, new_project())[1]
    assert [x["hint"] for x in rows] == ["R sum", "L sum"]
    assert analyze_gain_bridge(Path(os.environ["REWDO_S4MAX_MDAT"]), bridge, 6).status == "VERIFIED"


def test_raw_side_positions_stay_out(api, tmp_path):
    project = system()
    p = make(project, three=True, n=2, bridge=True, design="P2")
    record = simulate(api, project, p, tmp_path)
    record(0, 8, state())
    record(8, 16, state("Lewa"))
    record(16, 18, pr.bridge_state(p["steps"]["P2/GAIN/L sum"], project, True))
    record(18, 26, state("Prawa"))
    assert plan.counts(p) == (26, 26, 0)
    updated, lines = db.prepare_transfer(p, project)
    assert len(lines) == 10 and len(updated["sources"]) == 2
    assert {t["microphone"] for s in updated["sources"] for t in s["traces"]} == {"Lewa"}
    for s in p["steps"].values():
        assert ("source_id" in s["proof"]) == (s["mic_id"] == "P2")


def test_split_change(api, tmp_path):
    project = system()
    p = make(project, n=2)
    record = simulate(api, project, p, tmp_path)
    record(0, 4, state())
    record(4, 8, state())
    with pytest.raises(ValueError, match="inne warunki"):
        record(0, 0, state() | dict(mainGainDb=1.0), True)
    p["operation"] = None
    p["steps"][p["current"]]["proof"]["response_hash"] = "changed"
    with pytest.raises(ValueError, match="dane odpowiedzi"):
        record(0, 0, state(), True)


def test_old_plan_discovery(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    p = make(system(), pr.CONTROL)
    p["app"] = "20.36-dev1"
    store = db.Store(p["project_id"], p["plan_id"])
    try:
        store.save(p)
    finally:
        store.close()
    old = store.path.parents[4] / "20_36_dev1" / store.path.relative_to(store.path.parents[3])
    old.parent.mkdir(parents=True)
    store.path.rename(old)
    data = old.read_bytes()
    assert db.discover(p["project_id"]) == [old]
    store = db.Store(p["project_id"], p["plan_id"])
    try:
        store.save(store.decode(old))
        assert db.discover(p["project_id"]) == [store.path]
    finally:
        store.close()
    assert old.read_bytes() == data
