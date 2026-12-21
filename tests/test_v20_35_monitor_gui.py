import os
from pathlib import Path
import time
import threading
import tkinter as tk
from tkinter import ttk
import pytest
from test_v20_35_monitor import summary
from test_v20_35_monitor import api as fake_rew

from test_v20_33_gui import assert_buttons_visible, descendants
from rew_project import fingerprint, load_project
from rew_api_client import read_snapshot

api = fake_rew

pytestmark = pytest.mark.skipif(
    not os.environ.get("DISPLAY") and os.name != "nt", reason="Requires real Tk display"
)


def wait(host, predicate, timeout=12):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        host.update()
        if predicate():
            return
        time.sleep(0.015)
    pytest.fail("Nie zakończono operacji w oknie API.")


@pytest.fixture
def app(tmp_path, monkeypatch, request, api):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    from REWDO_GUI import App

    orig = tk.Tk.__init__

    def scaled(self, *args, **kwargs):
        orig(self, *args, **kwargs)
        self.tk.call("tk", "scaling", getattr(request, "param", 1.0) * 96 / 72)

    monkeypatch.setattr(tk.Tk, "__init__", scaled)
    host = App()
    errors = []
    host.report_callback_exception = lambda *exc: errors.append(exc)
    host.api_dialog()
    host.api.url.set(api.url)
    host.api.INTERVAL = 0.12
    host.update()
    yield host
    if api.block:
        api.block.set()
    if host.job:
        host.cancel()
        wait(host, lambda: not host.job)
    host.destroy()
    if host.session_reader.worker:
        host.session_reader.worker.join(5)
    assert not errors


def read(host):
    w = host.api
    w.once.invoke()
    wait(host, lambda: w.fresh and not w.pending and not w.requested)


@pytest.mark.parametrize("app", [1.0, 1.5], indirect=True)
def test_gui_layout_selection_and_loss(app, api):
    w = app.api
    before = fingerprint(app.project)
    read(app)
    assert_buttons_visible(w.window)
    w.table.selection_set("0")
    app.update()
    assert w.fetch.instate(["!disabled"])
    api.rows[0]["title"] = "Łódź — główne miejsce odsłuchu " + "ąęść" * 20
    api.rows.reverse()
    read(app)
    assert w.table.selection() == ("3",)
    assert w.labels[3] == "Zmieniony opis"
    api.code = 503
    w.once.invoke()
    wait(app, lambda: w.attempt == 3 and not w.pending)
    assert w.fetch.instate(["disabled"])
    assert w.table.selection() == ("3",) and w.failure
    assert len(w.rows) == 4
    w.fetch.invoke()
    assert app.job is None
    api.code = 200
    read(app)
    assert w.table.selection() == ()
    assert not list(Path(os.environ["LOCALAPPDATA"]).rglob("api_list_*"))
    assert fingerprint(app.project) == before
    w.window.geometry("900x550")
    app.update()
    assert_buttons_visible(w.window)
    w.history.invoke()
    app.update()
    assert any(isinstance(v, tk.Text) and "503" in v.get("1.0", "end") for v in descendants(w.window))


def test_gui_delta_stop_cancel_and_reopen(app, api):
    w = app.api
    w.toggle.invoke()
    wait(app, lambda: len(w.rows) == 4)
    w.table.selection_set("0")
    api.rows.extend([summary(i) for i in range(4, 17)])
    wait(app, lambda: len(w.rows) == 17)
    assert w.table.selection() == ("0",)
    assert w.labels.count("Nowy w REW") == 13
    api.block = threading.Event()
    wait(app, lambda: w.pending)
    w.toggle.invoke()
    api.rows = []
    api.block.set()
    wait(app, lambda: not w.reader.busy)
    assert len(w.rows) == 17 and not w.fresh
    old = w.session.data["session"]
    w.close()
    app.api_dialog()
    w = app.api
    w.url.set(api.url)
    w.once.invoke()
    wait(app, lambda: w.session and not w.pending)
    assert not w.fresh
    read(app)
    assert w.session.data["session"] == old
    assert not w.rows and "nie ma pomiarów" in w.notice.cget("text")
    assert set(p for _, p in api.calls) == {"/measurements", "/version"}


def test_gui_no_import_after_partial_response_or_address_edit(app, api):
    read(app)
    w = app.api
    w.table.selection_set("0")
    api.rows = [summary(0), "scalar"]
    api.bad_index = 2
    w.once.invoke()
    wait(app, lambda: w.attempt == 3 and not w.pending)
    assert w.fetch.instate(["disabled"]) and len(w.rows) == 4
    w.url.set("http://127.0.0.1:4899")
    assert not w.table.get_children() and not w.fresh


def test_gui_import_real_process_and_resume(app, api):
    api.missing = {"IR"}
    read(app)
    w = app.api
    w.table.selection_set("0", "1", "2", "3")
    app.update()
    w.fetch.invoke()
    wait(app, lambda: app.api is None and app.job is None)
    assert len(app.project["sources"]) == 1
    assert load_project(app.path)["sources"] == app.project["sources"]
    assert any(isinstance(v, tk.Text) and "0 z 4" in v.get("1.0", "end") for v in descendants(app))
    app.api_dialog()
    app.api.url.set(api.url)
    read(app)
    assert len(app.api.session.data["imports"]) == 1
    assert not app.api.session.warnings


def test_gui_reordered_no_uuid_blocks_actual_import(app, api):
    api.rows = [{"title": "L_MAIN"}, {"title": "R_MAIN"}]
    read(app)
    w = app.api
    w.table.selection_set("0")
    app.update()
    api.rows.reverse()
    w.fetch.invoke()
    wait(app, lambda: bool(w.failure))
    assert not app.project["sources"] and not w.fresh
    assert not list(Path(os.environ["LOCALAPPDATA"]).rglob("*.rewapi.json"))


def test_gui_raw_binding(app, api):
    read(app)
    w = app.api
    w.table.selection_set("0")
    w.raw.set(True)
    app.update()

    def submit():
        modal = next(v for v in w.window.winfo_children() if isinstance(v, tk.Toplevel))
        assert_buttons_visible(modal)
        fields = [v for v in descendants(modal) if isinstance(v, ttk.Entry)]
        for entry, value in zip(fields, ("MLP", "0", "-6,0")):
            entry.insert(0, value)
        for check in [v for v in descendants(modal) if isinstance(v, ttk.Checkbutton)]:
            check.invoke()
        next(
            v
            for v in descendants(modal)
            if isinstance(v, ttk.Button) and v.cget("text") == "Potwierdź i wczytaj"
        ).invoke()

    app.after(120, submit)
    app.after(
        3000,
        lambda: (
            [v.destroy() for v in w.window.winfo_children() if isinstance(v, tk.Toplevel)]
            if w.window.winfo_exists()
            else None
        ),
    )
    w.fetch.invoke()
    wait(app, lambda: app.api is None and app.job is None)
    src = app.project["sources"][0]
    state = read_snapshot(src["path"])["measurementState"]
    assert state["microphone"] == "MLP" and state["subGainDb"] == -6.0 and not src["mapping_confirmed"]


def test_gui_index_selection_expires_even_on_identical_refresh(app, api):
    api.rows = [{"title": "L_MAIN", "id": 1}, summary(42, "R_MAIN")]
    read(app)
    w = app.api
    w.table.selection_set("0", "1")
    app.update()
    read(app)
    assert w.table.selection() == ("1",)


def test_gui_disconnected_reopen_requires_fresh_list(app, api, monkeypatch):
    import urllib.error
    import urllib.request

    read(app)
    app.api.close()
    app.api_dialog()
    w = app.api
    w.url.set(api.url)
    w.INTERVAL = 0.1
    attempts = []

    def offline(*args, **kwargs):
        attempts.append(1)
        raise urllib.error.URLError("offline")

    with monkeypatch.context() as patch:
        patch.setattr(urllib.request.OpenerDirector, "open", offline)
        w.toggle.invoke()
        wait(app, lambda: w.attempt == 3 and not w.pending)
        assert not w.running and len(attempts) == 3
        assert w.once.cget("text") == "Ponów"
        assert "Brak połączenia z REW" in w.notice.cget("text")
        assert "nieaktualna" in w.notice.cget("text")
        assert len(w.rows) == 4 and w.rows[0].title == "L_MAIN"
        w.table.selection_set("0")
        app.update()
        assert w.fetch.instate(["disabled"])
    read(app)
    assert w.fresh and not w.table.selection() and w.labels == ["Stan początkowy"] * 4


def test_dev2_empty_map_transitions_and_recovery(app, api):
    api.rows = {}
    w = app.api
    w.toggle.invoke()
    wait(app, lambda: w.fresh)
    assert w.running and not w.rows and "nie ma pomiarów" in w.notice.cget("text")
    api.rows = [summary(i) for i in range(4)]
    wait(app, lambda: len(w.rows) == 4)
    assert w.labels == ["Nowy w REW"] * 4
    w.toggle.invoke()
    api.rows = {}
    w.once.invoke()
    wait(app, lambda: not w.requested and not w.pending)
    assert not w.fresh and w.fetch.instate(["disabled"])
    assert {r["status"] for r in w.session.data["known"].values()} == {"pending"}
    api.code = 503
    w.once.invoke()
    wait(app, lambda: w.attempt == 3)
    assert {r["status"] for r in w.session.data["known"].values()} == {"pending"}
    api.code = 200
    w.once.invoke()
    wait(app, lambda: not w.requested and not w.pending)
    assert not w.fresh
    read(app)
    assert not w.rows and {r["status"] for r in w.session.data["known"].values()} == {"removed"}
    api.rows = [summary(i) for i in range(4)]
    read(app)
    assert w.labels == ["Powrócił"] * 4
    assert len(w.session.data["known"]) == 4 and not app.project["sources"]
