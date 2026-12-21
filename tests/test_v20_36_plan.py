"""Independent fixed control series. No audio devices or real REW required."""

from pathlib import Path
from copy import deepcopy
import os, shutil
import pytest
import rew_session_plan as plan
import rew_plan_store as db
from rew_project import (
    new_project,
    put_measurement_preset,
    save_project,
    load_project,
    fingerprint,
    atomic_json,
)
from rew_api_client import REWApiClient
from rew_session_monitor import Session, BASE_VERSION
from test_v20_35_monitor import api as fake_rew, summary

api = fake_rew

EXPECTED = ["P1/L", "P1/R", "P1/L+R", "P2/L", "P2/R", "P2/L+R", "P3/L", "P3/R", "P3/L+R"]


@pytest.fixture
def case(tmp_path, monkeypatch, api):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    path = tmp_path / "projekt.json"
    project = new_project()
    key = put_measurement_preset(project, "Próba ąęż")["key"]
    project["reference_evidence"] = {"test": 1}
    save_project(path, project)
    p = plan.new_plan(
        project,
        path,
        key,
        "Po Dirac",
        ["MLP", "Lewa · 21 cm", "Prawa · 18 cm"],
        "test",
        "Acoustic reference",
        "test",
    )
    store = db.Store(project["id"], p["plan_id"])
    store.save(p)
    api.rows = [summary(i, c.replace("/", "_") + "_SUM") for i, c in enumerate(EXPECTED)] + [
        summary(9, "P2_L_SUM2")
    ]
    api.rows.reverse()
    session = Session(project["id"], api.url)
    rows = REWApiClient(api.url).list_measurements()
    session.accept(rows, BASE_VERSION)
    try:
        yield project, p, store, rows, session
    finally:
        store.close()


def choose(c, i, target=None, **kw):
    _, p, _, rows, session = c
    item = plan.api_item(rows[9 - i], session)
    plan.assign(
        p, target or EXPECTED[i], item, kw.get("origin", plan.ORIGINS[0]), True, kw.get("reason", "")
    )


def record(c, i=0, recover=False):
    project, p, store, rows, session = c
    if not recover:
        db.start_capture(p, EXPECTED[i])
        store.save(p)
    new = db.capture(
        deepcopy(p), project, store.folder, rows, session.data, lambda e: None, lambda: False, recover
    )
    store.save(new)
    p.update(new)


def test_mlp_and_queue(case):
    project, p, store, rows, session = case
    assert list(p["steps"]) == EXPECTED
    assert p["steps"]["P2/R"]["microphone"] == "Lewa · 21 cm"
    assert p["steps"]["P2/R"]["role"] == "R sum"
    for places in (["MLP"], ["M", "m ", "r"], ["", "L", "R"], ["L", "R"]):

        def create():
            return plan.new_plan(project, p["project_path"], p["key"], "Po Dirac", places, "0", "ref", "on")

        if len(places) == 1:
            assert list(create()["steps"]) == EXPECTED[:3]
        else:
            with pytest.raises(ValueError):
                create()


def test_missing_resume_and_transfer(case, api):
    project, p, store, rows, session = case
    initial = fingerprint(project)
    for indices in [[0, 1, 2], [3, 5], [6, 7, 8]]:
        for i in indices:
            choose(case, i)
        record(case, indices[0])
    assert p["current"] == "P2/R"
    assert plan.summary(p) == "Pozycja 2. Brakuje pomiaru R. Zapisano 8 z 9."
    plan.transition(p, plan.PARTIAL)
    store.save(p)
    store.close()
    with pytest.raises(ValueError):
        store.save(p)
    fresh = db.Store(project["id"], p["plan_id"])
    try:
        p = fresh.load()
        case = project, p, fresh, rows, session
        assert p["state"] == plan.PARTIAL and plan.counts(p) == (8, 9, 0)
        plan.transition(p, plan.ACTIVE)
        for i in (3, 9):
            with pytest.raises(ValueError):
                choose(case, i, "P2/R")
        for origin in plan.ORIGINS[2:]:
            with pytest.raises(ValueError):
                choose(case, 4, origin=origin)
        choose(case, 4)
        assert plan.counts(p) == (8, 9, 1)
        plan.clear(p, "P2/R")
        choose(case, 4)
        record(case, 4)
        plan.transition(p, plan.FINISHED)
        fresh.save(p)
        assert plan.counts(fresh.load()) == (9, 9, 0)
        assert project["reference_evidence"] == {"test": 1} and initial == fingerprint(project)
        assert not project["sources"]
        updated, preview = db.prepare_transfer(p, project)
        assert len(preview) == 9 and len(updated["sources"]) == 4
        assert updated["reference_evidence"] is None
        assert not any(s["raw_confirmed"] or s["timing_confirmed"] for s in updated["sources"])
        path = p["project_path"]
        db.commit_project(path, project, updated)
        assert db.prepare_transfer(p, load_project(path))[0] == updated
        b = p["steps"]["P2/R"]["proof"]
        assert b["position"] == 1 and b["uuid"] == "uuid-4"
        assert "9 z 9" in fresh.write_report(p).read_text("utf-8")
        assert all(m == "GET" for m, _ in api.calls)
        api.rows = []
        assert plan.counts(db.recheck(p, updated)) == (9, 9, 0)
        db.trace(db.find_source(updated, b["sha256"]), b)["role"] = "L sum"
        assert plan.counts(db.recheck(p, updated)) == (8, 9, 0)
        assert p["state"] == plan.PAUSED
    finally:
        fresh.close()


@pytest.mark.parametrize("reason", ["Kopia", "Obliczenie", "Nieustalone", "Pomiar bieżący"])
def test_origin(case, reason):
    with pytest.raises(ValueError):
        choose(case, 0, origin=reason)


def test_duplicate_identity_and_changed_list(case):
    project, p, store, rows, session = case
    choose(case, 0)
    with pytest.raises(ValueError, match="już przypisano"):
        choose(case, 0, "P2/L")
    with pytest.raises(ValueError):
        choose(case, 1, "P2/L")
    db.start_capture(p, "P1/L")
    with pytest.raises(ValueError, match="zmieniła"):
        db.capture(deepcopy(p), project, store.folder, rows[:-1], session.data, print, lambda: False)
    assert plan.counts(p) == (0, 9, 1)


def test_broken_save_and_lock(case, monkeypatch):
    project, p, store, rows, session = case
    with pytest.raises(ValueError):
        db.Store(project["id"], p["plan_id"])
    old = store.load()

    def fail(*a):
        raise OSError("Brak miejsca")

    monkeypatch.setattr(db, "atomic_json", fail)
    choose(case, 1)
    with pytest.raises(OSError):
        store.save(p)
    assert store.load() == old


def test_store_backup(case):
    project, p, store, *_ = case
    choose(case, 0)
    store.save(p)
    store.path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        store.load()
    assert plan.counts(store.restore()) == (0, 9, 0)
    store.path.write_text('{"data":{"schema":9}}', encoding="utf-8")
    with pytest.raises(ValueError):
        store.restore()


def test_recovery_before_commit(case):
    project, p, store, rows, session = case
    choose(case, 0)
    db.start_capture(p, "P1/L")
    store.save(p)
    db.capture(deepcopy(p), project, store.folder, rows, session.data, print, lambda: False)
    assert plan.counts(store.load()) == (0, 9, 1)
    record(case, recover=True)
    assert plan.counts(store.load()) == (1, 9, 0)


def test_move_replace_reject(case, tmp_path):
    project, p, store, *_ = case
    choose(case, 3)
    record(case, 3)
    choose(case, 9, "P2/L")
    assert plan.counts(p) == (1, 9, 1)
    plan.clear(p, "P2/L")
    b = p["steps"]["P2/L"]["proof"]
    old = Path(b["path"])
    dst = tmp_path / "kopia.json"
    shutil.copyfile(old, dst)
    item = db.inspect_file(dst, project)[1][0]
    with pytest.raises(ValueError):
        plan.assign(p, "P1/L", item, plan.ORIGINS[0], True)
    old.write_bytes(b"bad")
    assert plan.counts(db.recheck(p, project)) == (0, 9, 0)
    b["path"] = str(dst)
    assert plan.counts(db.recheck(p, project)) == (1, 9, 0)
    plan.reject(p, "P2/L", "Błędna pozycja")
    assert plan.counts(p) == (0, 9, 0)


def test_ir_and_gd_fail_individually(case, api):
    api.missing = {"IR", "GD"}
    choose(case, 0)
    record(case)
    q = case[1]["steps"]["P1/L"]["proof"]["quality"]
    assert q.count("Nie potwierdzono") == 2
    assert plan.counts(case[1]) == (1, 9, 0)


def test_project_preferences_failure(case, monkeypatch):
    project, p, store, *_ = case
    choose(case, 0)
    record(case)
    updated, _ = db.prepare_transfer(p, project)

    def prefs(path, data):
        atomic_json(path, data)
        raise OSError("preferences")

    monkeypatch.setattr(db, "save_project", prefs)
    assert "preferencji" in db.commit_project(p["project_path"], project, updated)
    with pytest.raises(ValueError):
        db.commit_project(p["project_path"], project, updated)


def test_archive_90(private_legacy_mdat):
    src, rows = db.inspect_file(private_legacy_mdat, new_project())
    assert len(rows) == 4 and {a["hint"] for a in rows} == {"L main", "R main", "L sub", "R sub"}
    assert not src["raw_confirmed"]


def test_archive_s4():
    path = os.getenv("REWDO_S4MAX_MDAT")
    if not path:
        pytest.skip("Optional private S4MAX archive")
    src, rows = db.inspect_file(path, new_project())
    assert len(rows) == 13 and sum(r["hint"] == "L+R" for r in rows) == 3
    assert sum(r["hint"] in ("R sum", "L sum") for r in rows) == 6
    assert not src["mapping_confirmed"]
