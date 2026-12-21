"""GUI-A. Syntetyczne źródła, proces użytkowy i artefakty rozdzielone od siebie."""
import copy
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import time

import pytest

from rew_project import changed, fingerprint, load_project, new_project, put_measurement_preset
from rew_workflow import run_task
from rew_user_report import write_summary
from rew_presentation import fits, describe, diagnostic, ordinary
from test_v20_32_workflow import valid_project
from test_v20_33_gui import descendants, assert_buttons_visible


@pytest.fixture
def window(tmp_path, monkeypatch, request):
    if not os.environ.get("DISPLAY") and os.name != "nt":
        pytest.skip("Tk wymaga ekranu")
    from REWDO_GUI import App
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profil"))
    init = tk.Tk.__init__
    def scaled(root, *args, **kwargs):
        init(root, *args, **kwargs)
        root.tk.call("tk", "scaling", getattr(request, "param", 1) * 96 / 72)
    monkeypatch.setattr(tk.Tk,"__init__",scaled)
    w=App()
    errors=[]
    w.report_callback_exception=lambda *args:errors.append(str(args[1]))
    w.update()
    yield w
    if w.job:
        w.cancel()
        wait(w)
    w.destroy()
    assert not errors


def wait(w):
    end=time.monotonic()+35
    while w.job and time.monotonic()<end:
        w.update()
        time.sleep(.025)
    assert w.job is None
    w.update()


def phase(project):
    project["configurations"][0]["settings"]["r_sub_ms"]=19
    changed(project)


def test_g05_worker_reports_actual_phase_side(valid_project,tmp_path):
    p=valid_project
    phase(p)
    r=run_task(p,tmp_path/"próba","verify")
    assert r["status"]=="needs_data"
    issue=r["issue"]
    assert issue["code"]=="REFERENCE_PHASE_MISMATCH" and issue["side"]=="R"
    assert issue["source_id"]==p["sources"][2]["id"]
    assert issue["checks"]["L_relative_phase"]["p90_deg"]<0.01
    assert issue["band_hz"]==[72,112.5]
    # Różnica opóźnień 4 ms daje 129,6 stopnia przy 90 Hz.
    assert 126<issue["median"]<135
    assert issue["median"]<issue["p90"]<163
    assert "prawej" in ordinary(p,r) and "wstrzymany" in ordinary(p,r)
    assert "P90" in diagnostic(p,r) and str(issue["p90"]) in diagnostic(p,r)
    assert "P90" not in ordinary(p,r,True)


@pytest.mark.parametrize("role,side",[("L main","L"),("R sub","R")])
def test_g05_level_role(valid_project,tmp_path,role,side,monkeypatch):
    import rew_workflow as wf
    reference=wf._reference_response
    def mismatch(*args):
        data=list(reference(*args))
        idx={"L main":0,"R sub":3}[role]
        data[idx]=data[idx]*2
        return tuple(data)
    monkeypatch.setattr(wf,"_reference_response",mismatch)
    r=run_task(valid_project,tmp_path/"poziom","verify")
    assert r["status"]=="needs_data"
    f=r["issue"]
    assert f["role"]==role and f["side"]==side and f["unit"]=="dB"
    assert f["median"]==pytest.approx(6.0206,abs=.001)
    assert "wstrzymano" in describe(r).reason and "P90" not in ordinary(valid_project,r)


@pytest.mark.parametrize("stat,limit,unit",[("median",10,"°"),("p90",20,"°"),("median",1,"dB"),("p90",2,"dB")])
@pytest.mark.parametrize("over",[False,True])
def test_g07_pre_rounding_limits(valid_project,tmp_path,monkeypatch,stat,limit,unit,over):
    import rew_workflow as wf
    # Podstawienie wyłącznie statystyki tuż przed właściwą decyzją kontrolera.
    real_response=wf._reference_response
    import numpy as np
    median,percentile=np.median,np.percentile
    calls=[]
    def inject(original):
        def read(*a,**k):
            calls.append(1)
            if len(calls)==(1 if unit=="°" else 3):
                return limit+(1e-8 if over else 0)
            return original(*a,**k)
        return read
    def start(*args):
        out=real_response(*args)
        if stat=="median":monkeypatch.setattr(np,"median",inject(median))
        else:monkeypatch.setattr(np,"percentile",inject(percentile))
        return out
    monkeypatch.setattr(wf,"_reference_response",start)
    r=run_task(valid_project,tmp_path/"granica","verify")
    assert r["status"]==("needs_data" if over else "ok"),r["message"]
    if over:
        assert r["issue"][stat]>limit and r["issue"][stat+"_limit"]==limit
        assert r["issue"]["unit"]==unit


@pytest.mark.parametrize("window",[1.,1.25,1.5],indirect=True)
def test_g01_g03_all_tabs_match(window):
    w=window
    w.minsize(0,0)
    for size in ["1120x730","890x590"]:
        w.geometry(size)
        for i in [0,2,1,0]:
            w.tabs.select(i)
            w.update()
            assert w.guide_button.winfo_ismapped()
            assert not w.guide_title["text"].startswith("⚠")
            assert len([b for b in descendants(w) if isinstance(b,ttk.Button) and b.winfo_ismapped()
                        and b.cget("style")=="Primary.TButton"])==1
            if not w.contrast:
                assert ttk.Style(w).lookup("Guide.TFrame","background").lower()=="#fffbf2"
                assert w.guide_title.master.master["background"].lower()=="#cd963d"
            assert_buttons_visible(w)
            assert not any(t.winfo_ismapped() for t in (w.comparison,w.traces,w.candidates,w.check_table))
            assert w.guide_reason.winfo_reqheight()<=w.guide_reason.winfo_height()+1
            assert w.guide_button.winfo_width()>=w.guide_button.winfo_reqwidth()-1
            if i==2:assert "zwrotnicy" in w.guide_reason["text"]


def test_g04_g05_g06_gui_to_report(window,valid_project,tmp_path,monkeypatch):
    w=window
    w.project=valid_project
    phase(w.project)
    w.refresh()
    w.start("verify")
    wait(w)
    r=w.shown_result()
    assert r and r["issue"]["side"]=="R"
    assert "prawej" in w.guide_title["text"] and "wstrzymany" in w.guide_reason["text"]
    assert not w.export_button.winfo_ismapped()
    path=tmp_path/"Podsumowanie próby.md"
    monkeypatch.setattr("REWDO_GUI.filedialog.asksaveasfilename",lambda **kwargs:str(path))
    w.summary()
    text=path.read_text()
    assert "prawej" in text and "reference.json" in text
    assert str(r["issue"]["median"]) not in text and "P90" not in text
    w.explain()
    w.update()
    content=next(x for x in descendants(w.viewer) if isinstance(x,tk.Text))
    assert "reference.json" in content.get("1.0","end")
    assert "P90" not in content.get("1.0","end")
    w.dismiss_view()
    w.details()
    w.update()
    content=next(x for x in descendants(w.viewer) if isinstance(x,tk.Text))
    raw=content.get("1.0","end")
    assert str(r["issue"]["p90"]) in raw and "P90" in raw
    w.tabs.select(2)
    w.update()
    assert w.viewer is None and w.shown_result() is None
    assert load_project(w.path)["runs"][-1]["issue"]==r["issue"]
    w.tabs.select(0)
    w.update()
    assert w.shown_result() is r
    w.project["analysis"]["fc_high"]=101
    changed(w.project)
    w.refresh()
    assert w.shown_result() is None
    assert not w.guide_title["text"].startswith("⚠")


def test_g08_preserve_user_data_and_reject_statistic(tmp_path):
    p=new_project()
    a,b=[put_measurement_preset(p,label)["key"] for label in ["P90_IR_R_007","Żółty | #B"]]
    r=dict(task="compare",status="ok",fingerprint=fingerprint(p),config_a=a,config_b=b,stage="Po Dirac",
           run_id="abc",message="P90 0.12345671",reasons=["P90 0.12345671"],summaries=["0.12345671"])
    p["listening"].append(dict(a=a,b=b,stage="Po Dirac",run_id="abc",choice="B",note="Zażółć <tekst> [P90]",level_matched=False))
    assert "P90_IR_R_007" in ordinary(p,r)
    assert "Zażółć <tekst> [P90]" in ordinary(p,r)
    target=tmp_path/"wynik.md"
    write_summary(target,p,r)
    saved=target.read_text()
    assert "0.12345671" not in saved and "0.12345671" in diagnostic(p,r)
    assert "Zażółć" in saved and "miarodajność" in saved
    assert "<tekst>" not in saved


@pytest.mark.parametrize("code",["error","cancelled","needs_data"])
def test_g25_g26_scope_and_retry(window,code):
    w=window
    p=w.project
    def run(kind,status):
        return dict(task=kind,run_id=kind+status,status=status,message="mediana 76.987123",
                    candidates=[],fingerprint=fingerprint(p))
    p["runs"].extend([run("standard","ok"),run("standard",code),run("verify","needs_data"),run("export","ok")])
    w.latest=p["runs"][-1]
    w.refresh()
    assert w.shown_result()["task"]=="verify"
    w.tabs.select(1)
    w.update()
    assert w.shown_result()["status"]==code
    assert "76.987123" not in w.guide_reason["text"]
    w.tabs.select(2)
    w.update()
    assert w.shown_result() is None
    w.autosave()
    w.project=load_project(w.path)
    w.refresh()
    assert w.shown_result() is None
    assert w.design_result["status"]==code


def test_g24_changed_selection_and_rollback(window,tmp_path,monkeypatch):
    w=window
    p=w.project
    a,b=[put_measurement_preset(p,label)["key"] for label in ["Wspólna nazwa","Wspólna nazwa"]]
    assert len(w.choices())==2
    r=dict(task="compare",run_id="ab",status="ok",config_a=a,config_b=b,stage="Po Dirac",fingerprint=fingerprint(p))
    p["runs"].append(r)
    w.tabs.select(2)
    w.refresh()
    w.update()
    assert w.shown_result() is r
    assert not w.choice.get()
    w.choice.set("B")
    w.listening()
    assert "miarodajność" in w.guide_reason["text"]
    w.matched.set(True)
    w.listening()
    assert "miarodajność" not in w.guide_reason["text"]
    w.stage_var.set("Przed Dirac")
    w.invalidate_comparison()
    w.update()
    assert w.shown_result() is None and not w.listen_row.winfo_ismapped()
    assert not fits(p,r,2,w.pair())
    w.present(r)
    assert w.shown_result() is None and w.stage_var.get()=="Przed Dirac"
    w.refresh()
    assert w.shown_result() is None
    assert len(p["listening"])==2


def test_g27_summary_keeps_existing_report_after_write_failure(valid_project,tmp_path,monkeypatch):
    path=tmp_path/"podsumowanie.md"
    path.write_text("poprzedni raport")
    def fail(*args):
        raise PermissionError
    monkeypatch.setattr(os,"replace",fail)
    with pytest.raises(PermissionError):
        write_summary(path,valid_project,{"task":"verify","status":"error"})
    assert path.read_text()=="poprzedni raport" and not list(tmp_path.glob(".summary-*"))


def test_g04_help_save_and_return(window,monkeypatch):
    w=window
    calls=[]
    monkeypatch.setattr(w,"save",lambda:calls.append("save"))
    w.tabs.focus_force()
    w.update()
    w.tabs.event_generate("<Control-s>")
    w.update()
    assert calls==["save"]
    w.tabs.event_generate("<F1>")
    w.update()
    win,=[x for x in w.winfo_children() if isinstance(x,tk.Toplevel) and x.winfo_ismapped()]
    win.focus_force()
    w.update()
    win.event_generate("<Escape>")
    w.update()
    assert not win.winfo_exists()
    w.guide_button.configure(command=lambda:calls.append("enter"))
    w.guide_button.focus_force()
    w.update()
    w.guide_button.event_generate("<Return>")
    w.update()
    assert calls==["save","enter"]


def test_g27_summary_protects_project(window,tmp_path,monkeypatch):
    w=window
    w.path=tmp_path/"dane.rewdo.json"
    w.project["runs"].append(dict(task="verify",run_id="run",status="needs_data",
        message="test",fingerprint=fingerprint(w.project)))
    w.autosave()
    before=w.path.read_bytes()
    w.refresh()
    errors=[]
    monkeypatch.setattr("REWDO_GUI.filedialog.asksaveasfilename",lambda **kwargs:str(w.path))
    monkeypatch.setattr("REWDO_GUI.messagebox.showerror",lambda *a,**k:errors.append(a))
    w.summary()
    assert len(errors)==1 and w.path.read_bytes()==before


def test_legacy_dev3(tmp_path, monkeypatch):
    from rew_project import sha256
    from rew_plan_store import Store, discover
    from rew_session_plan import new_plan
    from rew_plan_profiles import RAW
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    project = new_project()
    p = new_plan(
        project, tmp_path / "p.json", "", "Bazowe", ["MLP"], "test", "test", "test", mode=RAW, bridge=True
    )
    p["app"] = "20.36-dev3"
    store = Store(project["id"], p["plan_id"])
    try:
        store.save(p)
        old = store.path.parents[4] / "20_36_dev3" / store.path.relative_to(store.path.parents[3])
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


def test_g06_blocked_file_with_unknown_cause_and_single_side():
    from rew_session_data import phase_explanation
    report={"parity":{"status":"BLOCKED","phase":"BLOCKED","reason":"P90 SECRET"}}
    assert "wspólnego pomiaru" not in phase_explanation(report)
    report["missing_sums"]=["R"]
    text=phase_explanation(report)
    assert "prawej strony" in text and "lewej" not in text and "SECRET" not in text
    report["parity"]["status"]="PASS"
    assert not phase_explanation(report)
