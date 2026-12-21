import os
import tkinter as tk
from tkinter import ttk, messagebox
import threading
import pytest
from rew_project import put_measurement_preset, load_project, fingerprint
from rew_session_plan import counts, ORIGINS
from test_v20_35_monitor import api as fake_rew, summary
from test_v20_35_monitor_gui import wait
from test_v20_33_gui import descendants, assert_buttons_visible

api = fake_rew

pytestmark = pytest.mark.skipif(not os.environ.get("DISPLAY") and os.name != "nt", reason="Requires Tk")


@pytest.fixture
def app(tmp_path, monkeypatch, api, request):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    from REWDO_GUI import App

    orig = tk.Tk.__init__

    def scaled(self, *a, **kw):
        orig(self, *a, **kw)
        self.tk.call("tk", "scaling", getattr(request, "param", 1) * 96 / 72)

    monkeypatch.setattr(tk.Tk, "__init__", scaled)
    host = App()
    errors = []
    monkeypatch.setattr(messagebox, "showerror", lambda title, text, **kw: errors.append(str(text)))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **kw: True)
    host.report_callback_exception = lambda *e: errors.append(str(e[1]))
    put_measurement_preset(host.project, "Próba ąęć")
    host.autosave()
    host.open_plan()
    host.update()
    yield host
    if api.block:
        api.block.set()
    if host.job:
        wait(host, lambda: not host.job)
    host.destroy()
    if host.session_reader.worker:
        host.session_reader.worker.join(5)
    assert not errors


def start(host, api):
    d = host.plan_dialog
    d.config.set(next(iter(host.choices())))
    d.stage.set("Po Dirac")
    d.system.set("C1 i REL")
    d.level.set("test")
    d.timing.set("Acoustic reference")
    d.template.set("3POS")
    d.places[1].set("Lewa")
    d.places[2].set("Prawa")
    d.draft(True)
    d.system.set("")
    d.draft(False)
    assert d.system.get() == "C1 i REL"
    d.create()
    host.update()
    d.interval = 0.16
    d.url.set(api.url)
    d.connect()
    wait(host, lambda: d.fresh)
    return d


def pick(host, d, i):
    d.table.selection_set(str(i))

    def fill():
        children = list(descendants(d.window))
        combo = next(w for w in children if isinstance(w, ttk.Combobox))
        combo.set(ORIGINS[0])
        next(w for w in children if isinstance(w, ttk.Checkbutton)).invoke()
        next(
            w for w in children if isinstance(w, ttk.Button) and w.cget("text").startswith("Przypisz do ")
        ).invoke()

    host.after(50, fill)
    d.pick()


@pytest.mark.parametrize("app", [1.0, 1.5], indirect=True)
def test_gui_plan_full_restart(app, api):
    api.rows = [
        summary(i, t)
        for i, t in enumerate(
            [
                "MLP_L_SUM",
                "MLP_R_SUM",
                "MLP_LR_SUM",
                "P2_L_SUM",
                "P2_R_SUM",
                "P2_LR_SUM",
                "P3_L_SUM",
                "P3_R_SUM",
                "P3_LR_SUM",
            ]
        )
    ]
    old = fingerprint(app.project)
    d = start(app, api)
    assert_buttons_visible(d.window)
    for indices in [(0, 1, 2), (3, 5), (6, 7, 8)]:
        for i in indices:
            if i == 5:
                d.cells["P2/L+R"].invoke()
            pick(app, d, i)
        d.capture()
        wait(app, lambda: not d.job and d.fresh)
    assert counts(d.p) == (8, 9, 0)
    assert sum("✓" in b["text"] for b in d.cells.values())==8
    assert "✓" not in d.cells["P2/R"]["text"]
    assert d.p["current"] == "P2/R"
    assert fingerprint(app.project) == old
    if os.getenv("REWDO_TEST_SCREEN"):
        import subprocess

        d.window.lift()
        app.update()
        subprocess.run(
            [
                "import",
                "-window",
                str(d.window.winfo_id()),
                os.environ["REWDO_TEST_SCREEN"] + str(app.ui_scale) + ".png",
            ],
            check=True,
        )
    d.close()
    app.open_plan()
    d = app.plan_dialog
    d.resume()
    wait(app, lambda: not d.job)
    d.pause()
    wait(app, lambda: not d.job)
    d.url.set(api.url)
    d.connect()
    wait(app, lambda: d.fresh)
    assert counts(d.p) == (8, 9, 0)
    assert sum("✓" in b["text"] for b in d.cells.values())==8
    assert "✓" not in d.cells["P2/R"]["text"]
    pick(app, d, 4)
    assert counts(d.p) == (8, 9, 1)
    assert d.cells["P2/R"]["text"]=="Wskazano"
    assert sum("✓" in b["text"] for b in d.cells.values())==8
    d.capture()
    wait(app, lambda: not d.job)
    assert counts(d.p) == (9, 9, 0)
    assert all("✓" in b["text"] for b in d.cells.values())
    d.cells["P2/R"].event_generate("<FocusIn>")
    app.update()
    assert "prawa strona" in d.legend["text"] and "Zapisano" in d.legend["text"]
    d.finish()
    wait(app, lambda: not d.job)
    assert d.p["state"] == "Zakończona"
    d.transfer()
    wait(app, lambda: not d.job)
    assert len(load_project(app.path)["sources"]) == 4
    assert fingerprint(app.project) != old
    assert len(d.session.data["imports"]) == 4
    assert all(m == "GET" for m, _ in api.calls)
    d.close()
    wait(app, lambda: not app.job)


def test_cancel_inflight(app, api):
    api.rows = [summary(0, "L_SUM")]
    d = start(app, api)
    pick(app, d, 0)
    api.block = threading.Event()
    d.capture()
    d.stop_job()
    api.block.set()
    wait(app, lambda: not d.job)
    assert not app.project["sources"] and counts(d.p) == (0, 9, 1)


def test_offline_file_import(app, api):
    api.rows = [summary(0, "L_SUM")]
    d = start(app, api)
    pick(app, d, 0)
    d.capture()
    wait(app, lambda: not d.job)
    first = d.p["steps"]["P1/L"]["proof"]
    d.close()
    app.open_plan()
    d = app.plan_dialog
    d.config.set(next(iter(app.choices())))
    d.stage.set("Po Dirac")
    d.system.set("test")
    d.level.set("test")
    d.timing.set("test")
    d.create()
    d.choose_file(first["path"])
    wait(app, lambda: not d.job)
    pick(app, d, 0)
    d.capture()
    wait(app, lambda: not d.job)
    assert counts(d.p) == (1, 3, 0)
