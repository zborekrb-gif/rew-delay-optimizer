"""GUI-B — Tk, trwałość danych, zgodność planów i przerywanie."""
import copy
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import pytest
import rew_plan_profiles as pr
from rew_project import (active_config, load_project, put_config, put_measurement_preset,
                         new_project)
from rew_process import ProcessJob
from test_gui_a import window, wait
from test_v20_33_gui import descendants, assert_buttons_visible
from rew_plan_gui import GOALS


def widget(win, type_, label=None):
    return next(w for w in descendants(win) if isinstance(w,type_) and
                (label is None or w.cget("text")==label))


def editor(win,label):
    title=widget(win,ttk.Label,label)
    return title.master.grid_slaves(row=title.grid_info()["row"],column=1)[0]


def put(entry,value):
    entry.delete(0,"end")
    entry.insert(0,value)


def ref(w):
    return put_config(w.project,dict(fc=90,filter="BW48",l_main_ms=1,r_main_ms=2,
                      l_sub_ms=3,r_sub_ms=4),"Próba",console_confirmed=True)


def system(w):
    w.system()
    w.update()
    top=widget(w,tk.Toplevel)
    return top,widget(top,ttk.Button,"Zapisz ustawienia")


def test_g09_g10_consent_version_name_and_levels(window,monkeypatch):
    w=window
    key=ref(w)["key"]
    errors=[]
    monkeypatch.setattr(messagebox,"showerror",lambda title,text,**kw:errors.append(text))
    top,save=system(w)
    put(editor(top,"Nazwa"),"Punkt odniesienia")
    save.invoke()
    assert active_config(w.project)["key"]==key and active_config(w.project)["console_confirmed"]
    top,save=system(w)
    entry=editor(top,"Prawa kolumna [ms]")
    put(entry,"literówka")
    checks=[a for a in descendants(entry.master) if isinstance(a,ttk.Checkbutton)]
    assert len(checks)==2 and all(b.instate(["!selected"]) for b in checks)
    panel=widget(top,ttk.Label,"Lewy [dB]").master
    for i,value in enumerate(("-6","-4","konsola"),1):
        put(panel.grid_slaves(row=2,column=i)[0],value)
    save.invoke()
    assert len(errors)==1 and "Prawa kolumna" in errors[0] and top.winfo_exists()
    put(entry,"2,5")
    checks[0].invoke()
    save.invoke()
    assert len(errors)==2 and active_config(w.project)["key"]==key
    checks[0].invoke()
    save.invoke()
    p=load_project(w.path)
    assert active_config(p)["settings"]["r_main_ms"]==2.5
    assert active_config(p)["version"]==2 and not active_config(p)["console_confirmed"]
    assert p["gains"]["raw"]==dict(L=-6,R=-4,origin="konsola")
    assert p["gains"]["dirac"]["L"] is None and p["gains"]["listening"]["R"] is None
    top,_=system(w)
    combo=editor(top,"Zapisane ustawienia")
    combo.set(next(n for n,v in w.choices().items() if v==key))
    widget(top,ttk.Button,"Użyj wybranej wersji").invoke()
    assert active_config(load_project(w.path))["key"]==key


def test_g10_g28_save_failure(window,monkeypatch,tmp_path):
    w=window
    put_measurement_preset(w.project,"A")
    top,save=system(w)
    put(editor(top,"Nazwa"),"B")
    save.invoke()
    assert len(w.project["configurations"])==1 and active_config(w.project)["label"]=="B"
    path=w.path
    before=path.read_bytes()
    top,save=system(w)
    put(editor(top,"Nazwa"),"Nowa")
    errors=[]
    monkeypatch.setattr(messagebox,"showerror",lambda *a,**kw:errors.append(a))
    monkeypatch.setattr(filedialog,"asksaveasfilename",lambda **kw:str(tmp_path/"inna.json"))
    def failure(*args):
        raise OSError("test")
    monkeypatch.setattr("REWDO_GUI.save_project",failure)
    save.invoke()
    assert editor(top,"Nazwa").get()=="Nowa" and active_config(w.project)["label"]=="B"
    w.save(True)
    assert w.path==path and path.read_bytes()==before and len(errors)==2


def test_g11_sources_edits_and_conflict(window,monkeypatch):
    w=window
    for sid in ("a","b"):
        rows=[dict(name="Łódź "*16+str(i),role=r,preset="",stage="Bazowe",microphone="",id=str(i))
              for i,r in enumerate(("L sum","R sum"))]
        w.project["sources"].append(dict(id=sid,name="test.mdat",path=sid+"/test.mdat",stage="Bazowe",
            configuration="",raw_confirmed=False,session_confirmed=False,gain_state="",mapping_confirmed=False,
            traces=rows))
    w.refresh()
    w.source_filter.current(2)
    w.show_source()
    w.update()
    assert w.traces.get_children()==("b:0","b:1") and w.selected_source()["id"]=="b"
    monkeypatch.setattr(w,"start",lambda *a:None)
    w.mapping()
    w.update()
    top=widget(w,tk.Toplevel)
    mic=widget(top,ttk.Label,"Gdzie stał mikrofon?").master
    put(mic.grid_slaves(row=1,column=1)[0],"Fotel")
    widget(top,ttk.Treeview).selection_set("1")
    w.update()
    put(mic.grid_slaves(row=1,column=1)[0],"Kanapa")
    from rew_guidance import ROLE_LABELS
    mic.grid_slaves(row=1,column=0)[0].set(ROLE_LABELS["L sum"])
    save=widget(top,ttk.Button,"Potwierdź przypisanie i sprawdź")
    monkeypatch.setattr(messagebox,"askyesno",lambda *a,**kw:False)
    save.invoke()
    assert top.winfo_exists() and not w.project["sources"][1]["mapping_confirmed"]
    monkeypatch.setattr(messagebox,"askyesno",lambda *a,**kw:True)
    save.invoke()
    a,b=load_project(w.path)["sources"]
    assert [r["microphone"] for r in b["traces"]]==["Fotel","Kanapa"]
    assert b["checks"]["initial_roles"]["1"]=="R sum" and b["traces"][1]["role"]=="L sum"
    assert not a["mapping_confirmed"] and a["traces"][0]["microphone"]==""


def test_g13_monitor_details(window):
    window.api_dialog()
    window.update()
    m=window.api
    assert not m.address.winfo_ismapped() and "0" not in m.count["text"]
    m.settings.invoke()
    window.update()
    assert m.address.winfo_ismapped() and not m.pending and m.fetch.instate(["disabled"])
    m.settings.invoke()
    assert not m.connection.winfo_manager()
    m.close()


@pytest.mark.parametrize("mode,places,n,stereo,bridge,total",[
    (pr.RAW,1,2,False,False,8),(pr.RAW,1,3,False,False,10),
    (pr.RAW,1,3,False,True,12),(pr.RAW,1,3,True,False,13),
    (pr.RAW,3,3,False,True,32),(pr.RAW,3,3,True,True,41),
    (pr.AB,1,3,False,False,6),(pr.AB,3,3,False,False,18),
    (pr.TIME,1,3,False,False,12),(pr.TIME,3,3,False,False,36)])
def test_g16_g17_single_table(window,mode,places,n,stereo,bridge,total):
    w=window
    for label in ("Pierwsze","Drugie"):put_measurement_preset(w.project,label)
    for k,v in (("raw",-6),("listening",0)):w.project["gains"][k].update(L=v,R=v,origin="test")
    w.autosave()
    w.open_plan()
    d=w.plan_dialog
    d.goal.set(GOALS[mode])
    d.template.set("3POS" if places==3 else "MLP")
    d.places[1].set("Lewa")
    d.places[2].set("Prawa")
    d.n.set(str(n))
    if places==3 and mode==pr.RAW:d.design_view.set("Miejsce 2")
    if stereo:d.stereo.set("Tak")
    if bridge:d.bridge.set("Tak")
    d.config.set(list(w.choices())[0])
    d.key_b.set(list(w.choices())[1])
    d.system.set("C1 i REL")
    d.level.set("test")
    d.timing.set("wspólne")
    d.stage.set("Przed Dirac")
    w.update()
    assert str(total) in d.hint["text"] and d.mode.get()==mode
    d.create()
    w.update()
    if mode==pr.AB:assert d.p["stage"]=="Po Dirac"
    if mode==pr.RAW and places==3:assert d.p["design"]=="P2"
    assert len(d.queue_view.get_children())==total
    assert "Miejsce 1 z "+str(places) in d.where["text"] and "\\n" not in d.card["text"]
    assert d.queue_view.winfo_ismapped() and not d.table.winfo_ismapped()
    d.populate([(dict(title="L",hint="",date="",trace_id="id"),"Plik")])
    w.update()
    assert d.table.winfo_ismapped() and not d.queue_view.winfo_ismapped()
    assert not any(s["pick"] for s in d.p["steps"].values())
    d.list_button.invoke()
    w.update()
    assert d.queue_view.winfo_ismapped() and not d.table.winfo_ismapped()
    assert_buttons_visible(d.window)


def test_g18_changed_during_confirmation(window,monkeypatch):
    w=window
    put_measurement_preset(w.project,"A")
    w.autosave()
    w.open_plan()
    d=w.plan_dialog
    d.config.set(next(iter(w.choices())))
    d.stage.set("Po Dirac")
    for v in (d.system,d.level,d.timing):v.set("próba")
    d.create()
    def change(text):
        w.project["name"]="Zmiana poza podglądem"
        return True
    monkeypatch.setattr(d,"ask",change)
    with pytest.raises(ValueError,match="zmienił"):
        d.apply_transfer((copy.deepcopy(d.p),copy.deepcopy(w.project),["test"]))
    assert not d.job and not w.project["sources"]


def test_cancel_before_start_once(tmp_path):
    job=ProcessJob(dict(task="check"),tmp_path/"test")
    assert job.cancel() and not job.cancel()
    job.start()
    job.thread.join(4)
    assert job.process is None
    assert job.events.get_nowait()["result"]["status"]=="cancelled" and job.events.empty()


def test_cancel_repaint(window):
    window.start("check")
    job=window.job
    window.cancel()
    window.cancel()
    assert window.stop.instate(["disabled"])
    wait(window)
    assert job.cancelled.is_set() and window.latest["status"]=="cancelled"
    assert job.process is None or job.process.poll() is not None
    assert window.job is None and not window.stop.winfo_manager()


def test_legacy_dev4(tmp_path, monkeypatch):
    from rew_project import sha256
    from rew_plan_store import Store, discover
    from rew_session_plan import new_plan
    from rew_plan_profiles import RAW
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    project = new_project()
    p = new_plan(
        project, tmp_path / "p.json", "", "Bazowe", ["MLP"], "test", "test", "test", mode=RAW, bridge=True
    )
    p["app"] = "20.36-dev4"
    store = Store(project["id"], p["plan_id"])
    try:
        store.save(p)
        old = store.path.parents[4] / "20_36_dev4" / store.path.relative_to(store.path.parents[3])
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


def test_g12_same_name_relocation_detach(window,tmp_path,monkeypatch):
    from rew_project import sha256
    w=window
    old=tmp_path/"wejście.mdat"
    old.write_bytes(b"synthetic-original")
    new=tmp_path/"Łódź"/old.name
    new.parent.mkdir()
    new.write_bytes(b"other")
    digest=sha256(old)
    w.project["sources"].append(dict(id="entry",name=old.name,path=str(old),sha256=digest,stage="Po Dirac",
        configuration="",mapping_confirmed=False,traces=[dict(name="L",role="L sum",preset="",
        stage="Po Dirac",microphone="")]))
    w.refresh()
    w.traces.selection_set("entry:0")
    errors=[]
    monkeypatch.setattr(messagebox,"showerror",lambda *a,**kw:errors.append(a))
    monkeypatch.setattr(filedialog,"askopenfilename",lambda **kw:str(new))
    w.locate()
    assert len(errors)==1 and w.selected_source()["path"]==str(old)
    new.write_bytes(old.read_bytes())
    w.locate()
    assert load_project(w.path)["sources"][0]["path"]==str(new.resolve())
    monkeypatch.setattr(messagebox,"askyesno",lambda *a,**kw:True)
    w.detach_source()
    assert load_project(w.path)["sources"]==[] and sha256(old)==sha256(new)==digest
