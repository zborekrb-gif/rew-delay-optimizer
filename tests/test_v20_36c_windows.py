"""Odbiór 2C. Długie ścieżki, przekazanie do procesu i uruchamianie Tk."""

from pathlib import Path
import json
import os
import shutil
import threading
import tkinter as tk

import pytest

from rew_paths import io_path, windows_path
from rew_project import atomic_json, new_project, load_project, save_project, sha256
from rew_process import ProcessJob
from rew_tk_start import ApplicationRoot
from rew_plan_store import Store, discover
from rew_session_plan import new_plan
from rew_plan_profiles import RAW
from test_stage4_comparison import full_project
from test_stage3_project_time import project_for
from test_v20_35_monitor import api as fake_rew, summary
from rew_api_client import REWApiClient
from rew_session_monitor import BASE_VERSION, Session

api = fake_rew
display = pytest.mark.skipif(not os.environ.get("DISPLAY") and os.name != "nt", reason="Requires Tk")


def test_windows_names():
    local = "C:\\" + "ł" * 120 + "\\" + "w" * 124
    assert len(local) == 248
    assert windows_path(local[:-1]) == local[:-1]
    assert windows_path(local) == "\\\\?\\" + local
    assert windows_path(local[:-2] + "🎧").startswith("\\\\?\\")
    assert windows_path(local[:-20], 20).startswith("\\\\?\\")
    unc = "\\\\serwer\\udział\\pomiary\\" + "k" * 117 + "\\" + "z" * 120
    assert windows_path(unc) == "\\\\?\\UNC\\" + unc[2:]
    assert windows_path(windows_path(unc)) == windows_path(unc)
    assert windows_path("C:\\próba\\..\\dane", 280) == "\\\\?\\C:\\dane"
    for bad in ("AUX", "pomiary.", "wynik ", "dane:inny"):
        with pytest.raises(ValueError):
            windows_path(local + "\\" + bad)


@pytest.fixture
def deep(tmp_path):
    base = tmp_path / "długi katalog"
    name = base
    while len(str(name)) < 330:
        name = name / ("Łódź ąęść " + "d" * 54)
    try:
        yield name
    finally:
        native = io_path(base, reserve=400)
        if native.exists():
            shutil.rmtree(native)


@pytest.mark.parametrize("size", [235, 248, 260, 261, 315])
def test_lengths(tmp_path, size):
    parent = tmp_path / "próba"
    root = parent
    while size - len(str(root)) > 120:
        root = root / ("p" * 65)
    assert size > len(str(root)) + 1
    root = root / ("ę" * (size - len(str(root)) - 1))
    path = root / "request.json"
    assert len(str(root)) == size
    try:
        atomic_json(path, {"role": "L+R", "revision": 1})
        atomic_json(path, {"role": "L+R", "revision": 2})
        assert json.loads(io_path(path).read_text(encoding="utf-8"))["revision"] == 2
        assert [x.name for x in io_path(root).iterdir()] == ["request.json"]
    finally:
        native = io_path(parent, reserve=400)
        if native.exists():
            shutil.rmtree(native)


def test_atomic_replace_failure(deep, monkeypatch):
    path = deep / ("d" * 220 + ".json")
    atomic_json(path, {"old": 1})
    before = sha256(path)

    def denied(a, b):
        assert Path(a).parent == Path(b).parent
        raise PermissionError("test")

    with monkeypatch.context() as m:
        m.setattr(os, "replace", denied)
        with pytest.raises(PermissionError):
            atomic_json(path, {"old": 2})
    assert sha256(path) == before
    assert len(list(io_path(deep).iterdir())) == 1


def test_long_project_monitor_plan(deep, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(deep / "profil"))
    project = new_project()
    path = deep / "test.rewdo.json"
    save_project(path, project)
    assert load_project(path) == project
    p = new_plan(
        project, path, "", "Bazowe", ["MLP", "Lewa", "Prawa"], "test", "test", "test", mode=RAW, bridge=True
    )
    s = Store(project["id"], p["plan_id"])
    try:
        s.save(p)
        s.save(p)
        assert s.load() == p
        assert len(p["steps"]) == 32
        assert s.write_report(p).is_file()
        assert discover(project["id"]) == [s.path]
    finally:
        s.close()
    url = "http://127.0.0.1:4735"
    session = Session(project["id"], url)
    session.accept([], BASE_VERSION)
    assert Session(project["id"], url).data["session"] == session.data["session"]


def test_legacy_dev2(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    project = new_project()
    p = new_plan(
        project, tmp_path / "p.json", "", "Bazowe", ["MLP"], "test", "test", "test", mode=RAW, bridge=True
    )
    p["app"] = "20.36-dev2"
    store = Store(project["id"], p["plan_id"])
    try:
        store.save(p)
        old = store.path.parents[4] / "20_36_dev2" / store.path.relative_to(store.path.parents[3])
        old.parent.mkdir(parents=True)
        store.path.rename(old)
    finally:
        store.close()
    before = sha256(old)
    assert discover(project["id"]) == [old]
    store = Store(project["id"], p["plan_id"])
    try:
        store.save(store.decode(old))
        assert store.load()["steps"] == p["steps"]
        assert discover(project["id"]) == [store.path]
    finally:
        store.close()
    assert sha256(old) == before


def worker(out, project, task, args):
    job = ProcessJob(dict(project=project, out=str(out), task=task, args=args), out)
    job.start()
    job.thread.join(timeout=40)
    if job.thread.is_alive():
        job.cancel()
        job.thread.join(timeout=10)
        pytest.fail("Proces nie zakończył zadania.")
    result = json.loads((io_path(out) / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "ok", result.get("message")
    assert job.process.returncode == 0
    return result


@pytest.mark.parametrize("task", ["time_compare", "full_compare"])
def test_worker_deep_reports(tmp_path, deep, task):
    if task == "time_compare":
        project, args = project_for(tmp_path)
        key = "time_report_dir"
        names = {"WYNIK_I_NASTEPNY_KROK.md", "zanik_w_pasmach.csv", "powiazanie_pomiarow.csv"}
    else:
        project, args = full_project(tmp_path)
        key = "full_report_dir"
        names = {"CO_ZROBIC_TERAZ.md", "metryki_po_dirac.csv", "DANE_I_KONTROLE.json"}
    args.update(a=args.pop("config_a"), b=args.pop("config_b"))
    original = Path(project["sources"][0]["path"])
    dest = io_path(deep / original.name)
    dest.parent.mkdir(parents=True)
    shutil.copyfile(original, dest)
    project["sources"][0]["path"] = str(dest)
    out = deep / task
    result = worker(out, project, task, args)
    assert names.issubset({p.name for p in Path(result[key]).iterdir() if p.stat().st_size > 0})
    assert len(result["time_analysis"]["bands"]) == 60
    assert not list(io_path(out).glob("pending*"))
    assert sha256(dest) == sha256(original)


def test_deep_api_snapshot(api, deep):
    from dataclasses import asdict

    api.rows = [summary(i) for i in range(2)]
    rows = REWApiClient(api.url).list_measurements()
    args = dict(url=api.url, version=BASE_VERSION, measurements=[asdict(m) for m in rows])
    out = deep / "api_import"
    result = worker(out, new_project(), "api_import", args)
    assert len(result["source"]["traces"]) == 2 and not result["source"]["raw_confirmed"]
    assert sha256(out / "source.rewapi.json") == result["session_report"]["sha256"]
    assert io_path(out / "kontrola.md").is_file()


@display
@pytest.mark.parametrize(
    "message",
    [
        "Can't find a usable init.tcl in the following directories",
        'invalid command name "tcl_findLibrary"',
        'couldn\'t read file "lib/auto.tcl": No error',
    ],
)
def test_tk_recovery(message, monkeypatch):
    original = tk._tkinter.create
    calls = []

    def transient(*a, **kw):
        calls.append(True)
        if len(calls) < 3:
            raise tk.TclError(message)
        return original(*a, **kw)

    monkeypatch.setattr(tk._tkinter, "create", transient)
    root = ApplicationRoot()
    try:
        root.withdraw()
        assert root.winfo_exists() and len(calls) == 3
        assert root.tk.call("info", "commands", "ttk::style")
    finally:
        root.destroy()


@pytest.mark.parametrize(
    "msg,count", [('invalid command name "tcl_findLibrary"', 3), ("bad screen name", 1)]
)
def test_tk_fails_closed(monkeypatch, msg, count):
    calls = []

    def fail(*a, **kw):
        calls.append(1)
        raise tk.TclError(msg)

    monkeypatch.setattr(tk._tkinter, "create", fail)
    with pytest.raises(tk.TclError) as err:
        ApplicationRoot()
    assert len(calls) == count
    if count == 3:
        assert str(err.value.__cause__) == msg
    else:
        assert str(err.value) == msg


def test_tk_thread_guard():
    refused = []

    def invalid():
        try:
            ApplicationRoot()
        except RuntimeError as err:
            refused.append(str(err))

    t = threading.Thread(target=invalid)
    t.start()
    t.join(3)
    assert refused and "wątku" in refused[0]


@display
def test_tk_repeated_windows():
    for _ in range(12):
        root = ApplicationRoot()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
