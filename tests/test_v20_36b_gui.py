import os
import subprocess
import tkinter as tk
from tkinter import ttk
import pytest
import rew_plan_profiles as pr
from rew_session_plan import counts
from rew_project import load_project
from test_v20_35_monitor import api as fake_rew, summary
from test_v20_36_gui import app as gui_app, pick
from test_v20_35_monitor_gui import wait
from test_v20_33_gui import descendants, assert_buttons_visible

api = fake_rew
app = gui_app
pytestmark = pytest.mark.skipif(not os.environ.get("DISPLAY") and os.name != "nt", reason="Requires Tk")


def screen(d, tag):
    if os.getenv("REWDO_TEST_SCREEN") and os.name != "nt":
        d.window.update()
        subprocess.run(
            ["import", "-window", str(d.window.winfo_id()), os.environ["REWDO_TEST_SCREEN"] + tag + ".png"],
            check=True,
        )


def start(app, mode):
    d = app.plan_dialog
    d.mode.set(mode)
    d.system.set("Próba na danych syntetycznych")
    d.level.set("Test")
    d.timing.set("Acoustic reference")
    return d


@pytest.mark.parametrize("app", [1.5], indirect=True)
def test_time_gui(app):
    d = start(app, pr.TIME)
    d.template.set("3POS")
    d.places[1].set("Lewa")
    d.places[2].set("Prawa")
    d.config.set(next(iter(app.choices())))
    d.add_b.set("Próba B")
    d.stage.set("Przed Dirac")
    app.update()
    assert "36" in d.hint.cget("text")
    screen(d, "wizard")
    d.create()
    app.update()
    assert len(d.queue_view.get_children()) == 36
    d.select("P3/B/L+R")
    app.update()
    assert "Próba B" in d.card.cget("text")
    assert_buttons_visible(d.window)
    screen(d, "time")


def test_raw_gui(app, api):
    for name, value in [("raw", -6.0), ("listening", 0.0)]:
        app.project["gains"][name].update(L=value, R=value, origin="test")
    app.autosave()
    api.rows = [
        summary(i, t)
        for i, t in enumerate(
            [
                "L_MAIN",
                "L_SUB",
                "L_SUM1",
                "L_SUM2",
                "R_MAIN",
                "R_SUB",
                "R_SUM1",
                "R_SUM2",
                "R_SUM_SUB0",
                "L_SUM_SUB0",
            ]
        )
    ]
    d = start(app, pr.RAW)
    d.n.set("2")
    d.bridge.set("Tak")
    assert "10" in d.hint.cget("text")
    d.create()
    d.url.set(api.url)
    d.connect()
    wait(app, lambda: d.fresh)
    assert_buttons_visible(d.window)
    for i in range(8):
        pick(app, d, i)

    assert d.save_button["text"] in d.msg.get()

    def confirm():
        win = next(w for w in d.window.winfo_children() if isinstance(w, tk.Toplevel))
        children = list(descendants(win))
        for w in children:
            if isinstance(w, ttk.Checkbutton):
                w.invoke()
        entries = [w for w in children if isinstance(w, ttk.Entry)]
        entries[1].insert(0, "0")
        next(
            w for w in children if isinstance(w, ttk.Button) and w.cget("text") == "Potwierdź i zapisz"
        ).invoke()

    app.after(80, confirm)
    d.capture()
    wait(app, lambda: not d.job and d.fresh)
    assert counts(d.p) == (8, 10, 0)
    screen(d, "raw")
    for i in (9, 8):
        pick(app, d, i)
    d.capture()
    wait(app, lambda: not d.job)
    assert counts(d.p) == (10, 10, 0)
    assert not app.project["sources"]

    def approve():
        if not d.job and not d.window.winfo_exists():
            return
        for w in descendants(d.window):
            if isinstance(w, ttk.Button) and w.cget("text") == "Potwierdź i przekaż":
                w.invoke()
                return
        app.after(60, approve)

    app.after(80, approve)
    d.transfer()
    wait(app, lambda: not d.job and len(app.project["sources"]) == 2)
    assert [s["stage"] for s in load_project(app.path)["sources"]] == ["Bazowe", "Zmiana poziomu"]
