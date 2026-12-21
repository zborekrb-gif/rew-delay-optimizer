"""REWDO 20.36-dev5. Guided measurement, design and listening workflow."""
from __future__ import annotations
import copy
import json
import os
import queue
import subprocess
import time
import tkinter as tk
import rew_theme
from rew_presentation import GROUPS, NAMES, describe, diagnostic, fits, ordinary, source_state, notes, Notice
from pathlib import Path
from rew_paths import io_path
from tkinter import ttk, filedialog, messagebox
from rew_project import (STAGES, STEPS, ROLES, active_config, changed, fingerprint, load_project,
    new_project, number, put_config, put_measurement_preset, relocate, result_is_current, save_project, uid, user_dir, utc_now)
from rew_process import ProcessJob
from rew_tk_start import ApplicationRoot
from rew_session_monitor import Reader
from rew_guidance import ROLE_LABELS, STAGE_LABELS, stage_label, stage_value, plan, next_step, help_text, current_run

from rew_app_metadata import APP_VERSION


def __getattr__(name):
    # Legacy developer API remains testable, but is not the normal application.
    if name in {"MODES", "build_command", "_repair_log_text", "_decode_process_line"}:
        import rew_legacy_launcher
        return getattr(rew_legacy_launcher, name)
    raise AttributeError(name)


def folder(path):
    if os.name == "nt":
        os.startfile(str(io_path(path).resolve()))
    else:
        subprocess.Popen(["xdg-open", str(Path(path).resolve())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class ScrolledTable(ttk.Treeview):
    def __init__(self, parent, **kwargs):
        self.container = ttk.Frame(parent)
        super().__init__(self.container, **kwargs)
        self.container.columnconfigure(0, weight=1)
        self.container.rowconfigure(0, weight=1)
        super().grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(self.container, orient="vertical", command=self.yview)
        horizontal = ttk.Scrollbar(self.container, orient="horizontal", command=self.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)

    def grid(self, *args, **kwargs):
        return self.container.grid(*args, **kwargs)

    def pack(self, *args, **kwargs):
        return self.container.pack(*args, **kwargs)


def table(parent, columns, height=5):
    t = ScrolledTable(parent, columns=[c[0] for c in columns], show="headings", height=height, selectmode="browse")
    scale=max(1.0,float(parent.tk.call("tk","scaling"))/(96/72))
    for key, label, width in columns:
        t.heading(key, text=label)
        t.column(key, width=int(width*scale), minwidth=int(60*scale))
    return t


def field(parent, row, label, value="", choices=None, width=28):
    ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=5, pady=4)
    var = tk.StringVar(value="" if value is None else value)
    widget = ttk.Entry(parent, textvariable=var, width=width) if choices is None else ttk.Combobox(parent, textvariable=var, values=list(choices), state="readonly", width=width)
    widget.grid(row=row, column=1, sticky="ew", padx=5, pady=4)
    return var


class App(ApplicationRoot):
    def __init__(self):
        super().__init__()
        self.title(f"REWDO {APP_VERSION} — od pomiaru do odsłuchu")
        self.ui_scale=max(1.0,float(self.tk.call("tk","scaling"))/(96/72))
        self.geometry(f"{min(int(1120*self.ui_scale),self.winfo_screenwidth()-60)}x{min(int(730*self.ui_scale),self.winfo_screenheight()-90)}")
        self.minsize(min(int(840*self.ui_scale),self.winfo_screenwidth()-60),min(int(560*self.ui_scale),self.winfo_screenheight()-90))
        self.project, self.path = new_project(), None
        self.job, self.latest, self.design_result, self.compare_result = None, None, None, None
        self._stopping=False
        self.time_result, self.time_window = None, None
        self.full_window=None
        self.plan_dialog=None
        self.session_reader=Reader()
        self.log, self.stage, self.api = [], "Projekt gotowy. Zacznij od zalecanego kroku u góry.", None
        try:
            prefs = user_dir()/"preferences.json"
            if prefs.is_file():
                self.path = io_path(json.loads(prefs.read_text(encoding="utf-8"))["last_project"])
                self.project = load_project(self.path)
        except Exception as exc:
            self.path = None
            self.stage = f"Nie przywrócono projektu: {exc}. Wskaż go przez Projekt → Otwórz."
        rew_theme.install(self)
        self.measure_result = None
        self.viewer = None
        self.columnconfigure(0,weight=1)
        self.rowconfigure(1,weight=1)
        self.busy_widgets=[]
        top=ttk.Frame(self,padding=(0,12),style="Top.TFrame")
        top.grid(row=0,column=0,sticky="ew",padx=23)
        top.columnconfigure(1,weight=1)
        ttk.Label(top,text="REWDO   /",style="Brand.Top.TLabel").grid(row=0,column=0,sticky="w")
        self.header=ttk.Label(top,style="Top.TLabel")
        self.header.grid(row=0,column=1,sticky="w",padx=12)
        menu=ttk.Menubutton(top,text="Projekt")
        items=tk.Menu(menu,tearoff=False)
        for title,fn in (("Nowy",self.new),("Otwórz",self.open),("Zapisz",self.save),("Zapisz jako…",lambda:self.save(True))):
            items.add_command(label=title,command=fn)
        menu["menu"]=items
        menu.grid(row=0,column=2,padx=4)
        self.busy_widgets.append(menu)
        self.button(top,"Mój system",self.system).grid(row=0,column=3,padx=4)
        ttk.Button(top,text="Pomoc",command=self.guide_dialog).grid(row=0,column=4,padx=4)
        self.tabs=ttk.Notebook(self)
        self.tabs.grid(row=1,column=0,sticky="nsew",padx=21)
        self.pages=[]
        self.hints=[]
        for i,name in enumerate(STEPS):
            sheet=ttk.Frame(self.tabs,padding=(20,15,20,5))
            sheet.columnconfigure(0,weight=1)
            sheet.rowconfigure(2,weight=1)
            self.tabs.add(sheet,text=name)
            ttk.Label(sheet,text=name,style="Heading.TLabel").grid(row=0,column=0,sticky="w")
            if i==1:
                self.ref_label=ttk.Label(sheet)
                self.ref_label.grid(row=0,column=0,sticky="e")
            edge=tk.Frame(sheet,background=self.edge)
            edge.grid(row=1,column=0,sticky="ew",pady=(12,16))
            guide=ttk.Frame(edge,padding=(16,12),style="Guide.TFrame")
            guide.pack(fill="x",padx=(2,0))
            guide.columnconfigure(0,weight=1)
            heading=ttk.Label(guide,style="GuideTitle.TLabel",justify="left")
            heading.grid(row=0,column=0,sticky="w")
            reason=ttk.Label(guide,style="Guide.TLabel",wraplength=550,justify="left")
            reason.grid(row=1,column=0,sticky="ew",pady=(3,0))
            action=self.button(guide,"Zacznij",self.follow)
            action.configure(style="Primary.TButton")
            action.grid(row=0,column=1,rowspan=2,padx=(12,0),sticky="e")
            self.hints.append((heading,reason,action))
            page=ttk.Frame(sheet)
            page.columnconfigure(0,weight=1)
            page.grid(row=2,column=0,sticky="nsew")
            self.pages.append(page)
        self.measurements_page()
        self.design_page()
        self.compare_page()
        bottom=ttk.Frame(self,padding=(16,9))
        bottom.grid(row=2,column=0,sticky="ew",padx=21,pady=(0,14))
        bottom.columnconfigure(0,weight=1)
        self.status=ttk.Label(bottom,text="",wraplength=320)
        self.status.grid(row=0,column=0,sticky="w")
        self.stop=ttk.Button(bottom,text="Przerwij",command=self.cancel,state="disabled")
        self.stop.grid(row=0,column=1,padx=4)
        self.stop.grid_remove()
        for col,(title,fn) in enumerate((("Szczegóły",self.explain),("Zapisz podsumowanie",self.summary),("Diagnostyka",self.details)),2):
            ttk.Button(bottom,text=title,command=fn,style="Link.TButton").grid(row=0,column=col,padx=3)
        self.refresh()
        self.tabs.select(min(2,max(0,self.project["ui"]["step"])))
        self.refresh_guide()
        self.tabs.bind("<<NotebookTabChanged>>",self.step_changed)
        self.bind("<F1>",lambda event:self.guide_dialog())
        self.bind("<Control-s>",lambda event:self.save())
        self.bind("<Configure>",self.resize_help,add="+")
        self.protocol("WM_DELETE_WINDOW",self.close)
        self._poll_timer=self.after(100,self.poll)
        if not self.bind_class("TButton","<Return>"):
            self.bind("<Return>",self.activate,add="+")
        if self.stage.startswith("Nie przywrócono"):
            self.status.configure(text="Nie przywrócono projektu. Wybierz Projekt → Otwórz.")

    def activate(self,event):
        if isinstance(event.widget,ttk.Button):
            event.widget.invoke()
            return "break"

    def button(self,parent,title,fn):
        b=ttk.Button(parent,text=title,command=fn)
        self.busy_widgets.append(b)
        return b

    def description(self,page,text):
        label=ttk.Label(page,text=text,wraplength=950)
        label.grid(row=0,column=0,sticky="w",pady=(0,8))
        page.bind("<Configure>",lambda event:label.configure(wraplength=max(300,event.width-25)),add="+")

    def measurements_page(self):
        p=self.pages[0]
        row=ttk.Frame(p)
        row.grid(row=1,column=0,sticky="ew",pady=(0,10))
        self.row_files=row
        self.button(row,"Plan sesji",self.open_plan).pack(side="left")
        self.button(row,"Odczytaj z REW",self.api_dialog).pack(side="left",padx=6)
        self.file_btn=self.button(row,"Wczytaj plik",self.import_file)
        self.file_btn.pack(side="left")
        self.source_btn=ttk.Menubutton(row,text="Źródła")
        menu=tk.Menu(self.source_btn,tearoff=False)
        for name,fn in (("Opisz pomiary",self.mapping),("Wskaż przeniesiony plik",self.locate),("Odłącz plik",self.detach_source)):
            menu.add_command(label=name,command=fn)
        self.source_btn["menu"]=menu
        self.busy_widgets.append(self.source_btn)
        self.source_btn.pack(side="left",padx=6)
        self.recheck=self.button(row,"Sprawdź pomiary",lambda:self.start("check"))
        self.recheck.pack(side="left")
        self.empty=ttk.Frame(p)
        self.empty.grid(row=2,column=0,sticky="nsew",pady=6)
        for title,text,action in (("Plan sesji","Uzupełnij pomiary w kolejnych miejscach mikrofonu.",self.open_plan),
                                  ("Odczytaj z REW","Wybierz pomiary z otwartej sesji.",self.api_dialog)):
            card=ttk.Frame(self.empty,padding=(4,14))
            card.pack(fill="x")
            self.button(card,title,action).pack(side="right")
            ttk.Label(card,text=text,wraplength=420).pack(side="left")
            ttk.Separator(self.empty).pack(fill="x")
        self.source_ids=[]
        self.source_filter=ttk.Combobox(row,state="readonly",width=12)
        self.source_filter.pack(side="left",expand=True,fill="x",padx=(8,0))
        self.source_filter.bind("<<ComboboxSelected>>",self.show_source)
        self.busy_widgets.append(self.source_filter)
        self.traces=table(p,[("source","Plik",145),("name","Nazwa w REW",180),("config","Ustawienie",125),("element","Co grało",170),("channel","Kanał",60),("mic","Miejsce mikrofonu",160),("stage","Etap pomiaru",175)],5)
        self.traces.grid(row=2,column=0,sticky="nsew")
        p.rowconfigure(2,weight=2)
        self.traces.bind("<Double-1>",lambda e:self.mapping())
        self.traces.bind("<Return>",lambda e:self.mapping())
        self.traces.bind("<<TreeviewSelect>>",self.trace_info)
        self.source_info=ttk.Label(p,wraplength=800)
        self.source_info.grid(row=7,column=0,sticky="ew",pady=3)
        self.measure_summary=ttk.Label(p,text="",wraplength=950,justify="left")
        self.measure_summary.grid(row=3,column=0,sticky="ew",pady=8)
        self.gain_label=ttk.Label(p,wraplength=950)
        self.check_table=table(p,[("item","Co sprawdzono",240),("state","Wynik",130),("message","Co ustalono / czego brakuje",560)],3)
        self.check_table.grid(row=4,column=0,sticky="nsew")
        p.rowconfigure(4,weight=1)
        self.check_table.bind("<<TreeviewSelect>>",self.check_selected)
        note_frame=ttk.Frame(p)
        note_frame.grid(row=5,column=0,sticky="ew",pady=(4,0))
        note_frame.columnconfigure(0,weight=1)
        self.check_note=tk.Text(note_frame,wrap="word",font=(self.font_family,10),height=2,width=60,relief="flat",state="disabled",background=self.paper)
        self.check_note.grid(row=0,column=0,sticky="ew")
        note_scroll=ttk.Scrollbar(note_frame,command=self.check_note.yview)
        note_scroll.grid(row=0,column=1,sticky="ns")
        self.check_note.configure(yscrollcommand=note_scroll.set)
        actions=ttk.Frame(p)
        actions.grid(row=6,column=0,sticky="ew",pady=(6,0))
        self.measure_actions=actions
        self.button(actions,"Sprawdź obecne ustawienie",lambda:self.start("verify")).pack(side="left")
        ttk.Button(actions,text="Jak wykonać brakujący pomiar?",command=lambda:self.guide_dialog("sessions")).pack(side="left",padx=8)

    def design_page(self):
        p=self.pages[1]
        row=ttk.Frame(p)
        row.grid(row=1,column=0,sticky="ew")
        self.button(row,"Znajdź ustawienia",lambda:self.start("standard")).pack(side="left")
        self.button(row,"Własna zwrotnica",lambda:self.start("custom")).pack(side="left",padx=8)
        ttk.Button(row,text="Jak wybrać?",command=lambda:self.guide_dialog("design")).pack(side="left")
        self.design_summary=ttk.Label(p,text="Najpierw potwierdź pomiary, poziomy i odniesienie. OFF/OFF, all-pass wyłączony.",wraplength=950)
        self.design_summary.grid(row=2,column=0,sticky="ew",pady=10)
        self.design_help=ttk.Frame(p,padding=(4,8))
        self.design_help.grid(row=3,column=0,sticky="ew")
        for label,heading in (("Obecne ustawienie","Wpisz wartości z konsoli"),("Pomiary bazowe","Sprawdź przypisania"),("Dobór zwrotnicy","Po sprawdzeniu ustawienia")):
            item=ttk.Frame(self.design_help,padding=(0,12))
            item.pack(fill="x")
            ttk.Label(item,text=label).pack(side="left")
            ttk.Label(item,text=heading).pack(side="right")
            ttk.Separator(self.design_help).pack(fill="x")
        self.candidates=table(p,[("setting","Ustawienie",330),("evidence","Podstawa wyboru",340)],3)
        self.candidates.grid(row=3,column=0,sticky="ew")
        self.candidates.bind("<<TreeviewSelect>>",self.select_candidate)
        self.candidate_note=ttk.Label(p,wraplength=950,justify="left")
        self.candidate_note.grid(row=4,column=0,sticky="ew",pady=8)
        self.design_plot=ttk.Frame(p)
        self.design_plot.grid(row=5,column=0,sticky="nsew")
        p.rowconfigure(5,weight=1)
        row=ttk.Frame(p)
        row.grid(row=6,column=0,sticky="ew",pady=(8,0))
        self.export_row=row
        self.export_button=self.button(row,"Przygotuj ustawienia do testu",self.export)

    def compare_page(self):
        page=self.pages[2]
        page.rowconfigure(0,weight=1)
        view=self.compare_view=tk.Canvas(page,highlightthickness=0,background=self.paper)
        view.grid(row=0,column=0,sticky="nsew")
        vertical=ttk.Scrollbar(page,command=view.yview)
        vertical.grid(row=0,column=1,sticky="ns")
        horizontal=ttk.Scrollbar(page,orient="horizontal",command=view.xview)
        view.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)
        p=ttk.Frame(view)
        p.columnconfigure(0,weight=1)
        item=view.create_window(0,0,anchor="nw",window=p)
        def fit(event):
            width=max(view.winfo_width(),1)
            if width>view.winfo_width():
                horizontal.grid(row=1,column=0,sticky="ew")
            else:
                horizontal.grid_remove()
            height=p.winfo_reqheight()
            if height>view.winfo_height():
                vertical.grid()
            else:
                vertical.grid_remove()
            view.itemconfigure(item,width=width)
            view.configure(scrollregion=(0,0,width,height))
        view.bind("<Configure>",fit)
        p.bind("<Configure>",fit)
        def reveal(event):
            w=event.widget
            if not str(w).startswith(str(p)+"."):
                return
            for origin,size,start,length,total,offset,move in (
                (w.winfo_rootx(),w.winfo_width(),view.winfo_rootx(),view.winfo_width(),p.winfo_width(),view.canvasx(0),view.xview_moveto),
                (w.winfo_rooty(),w.winfo_height(),view.winfo_rooty(),view.winfo_height(),p.winfo_height(),view.canvasy(0),view.yview_moveto)):
                delta=min(0,origin-start) or max(0,origin+size-start-length)
                if delta:
                    move((offset+delta)/max(1,total))
        self.bind("<FocusIn>",reveal,add="+")
        def wheel(event):
            if str(event.widget).startswith(str(view)+".") and not isinstance(event.widget,(ttk.Treeview,ttk.Combobox)):
                view.yview_scroll(-1 if event.delta>0 or event.num==4 else 1,"units")
        for seq in ("<MouseWheel>","<Button-4>","<Button-5>") if self.tk.call("tk","windowingsystem")=="x11" else ("<MouseWheel>",):
            self.bind(seq,wheel,add="+")
        row=ttk.Frame(p)
        row.grid(row=1,column=0,sticky="ew")
        self.stage_var=tk.StringVar(value=self.project["ui"].get("compare_stage","Po Dirac"))
        stage_combo=ttk.Combobox(row,textvariable=self.stage_var,values=("Przed Dirac","Po Dirac"),state="readonly",width=14)
        stage_combo.pack(side="left")
        stage_combo.bind("<<ComboboxSelected>>",self.invalidate_comparison)
        self.busy_widgets.append(stage_combo)
        self.a_var,self.b_var=tk.StringVar(),tk.StringVar()
        self.compare_combos=[]
        for title,var in ((" A:",self.a_var),(" B:",self.b_var)):
            ttk.Label(row,text=title).pack(side="left")
            combo=ttk.Combobox(row,textvariable=var,state="readonly",width=12)
            combo.pack(side="left",padx=4,expand=True,fill="x")
            combo.bind("<<ComboboxSelected>>",self.invalidate_comparison)
            self.busy_widgets.append(combo)
            self.compare_combos.append(combo)
        actions=ttk.Frame(p)
        actions.grid(row=2,column=0,sticky="ew",pady=6)
        self.button(actions,"Porównaj poziomy",self.compare).pack(side="left")
        self.add_name=self.button(actions,"Dodaj nazwę",self.add_preset)
        self.add_name.pack(side="left",padx=5)
        self.button(actions,"Pełne porównanie…",self.full_dialog).pack(side="left")
        self.button(actions,"Wybrzmiewanie…",self.time_dialog).pack(side="left",padx=5)
        self.pair_row=row
        self.compare_actions=actions
        self.compare_help=ttk.Frame(p,padding=(3,8))
        self.compare_help.grid(row=3,column=0,sticky="ew")
        for letter,info in [("A","Ustawienie odniesienia"),("B","Ustawienie do sprawdzenia")]:
            line=ttk.Frame(self.compare_help,padding=(0,12))
            line.pack(fill="x")
            ttk.Label(line,text=letter,font=(self.font_family,11,"bold")).pack(side="left")
            ttk.Label(line,text=info).pack(side="left",padx=14)
            ttk.Separator(self.compare_help).pack(fill="x")
        self.compare_summary=ttk.Label(p,text="",wraplength=650)
        self.compare_summary.grid(row=3,column=0,sticky="ew",pady=(0,6))
        self.comparison=table(p,[("mic","Miejsce mikrofonu",220),("role","Porównane pomiary",260)],3)
        self.comparison.grid(row=4,column=0,sticky="ew")
        self.comparison.bind("<<TreeviewSelect>>",self.compare_curve)
        self.compare_plot=ttk.Frame(p,height=230)
        self.compare_plot.pack_propagate(False)
        self.compare_plot.grid(row=5,column=0,sticky="nsew")
        p.rowconfigure(5,weight=1)
        row=self.listen_row=ttk.LabelFrame(p,text="Twój odsłuch",padding=6)
        row.grid(row=6,column=0,sticky="ew",pady=(6,0))
        row.columnconfigure(3,weight=1)
        self.choice=tk.StringVar()
        self.vote=ttk.Combobox(row,textvariable=self.choice,values=("A","B","brak wyraźnej różnicy"),state="readonly",width=23)
        self.vote.grid(row=0,column=0,padx=4)
        self.matched=tk.BooleanVar(value=False)
        ttk.Checkbutton(row,text="Wyrównano głośność",variable=self.matched).grid(row=0,column=1,padx=4)
        self.button(row,"Zapisz odsłuch",self.listening).grid(row=0,column=2,padx=4)

        self.note=tk.StringVar()
        ttk.Entry(row,textvariable=self.note).grid(row=1,column=0,columnspan=4,sticky="ew",pady=4)
        ttk.Label(row,text="Notatka z odsłuchu").grid(row=2,column=0,columnspan=4,sticky="w")

    def autosave(self):
        if self.path is None:
            self.path=user_dir()/"projekty"/self.project["id"]/"projekt.rewdo.json"
        save_project(self.path,self.project)

    def resize_help(self,event=None):
        if event is not None and event.widget is not self:
            return
        width=self.winfo_width()
        size=(width,tuple(btn.winfo_reqwidth() for _,_,btn in self.hints))
        if getattr(self,"_wrap_size",None)==size:return
        self._wrap_size=size
        self.source_info.configure(wraplength=max(400,width-130))
        for heading,reason,action in self.hints:
            wrap=max(205,width-170-action.winfo_reqwidth())
            for label in (heading,reason):
                label.configure(wraplength=wrap)
        for widget in (self.measure_summary,self.design_summary,self.candidate_note,self.compare_summary):
            widget.configure(wraplength=max(290,width-130))
        self.ref_label.configure(wraplength=max(180,width-410))
        self.header.configure(wraplength=max(145,width-540))
        self.status.configure(wraplength=max(135,width-int(455*self.ui_scale)))

    def pair(self):
        choices=self.choices()
        return (choices.get(self.a_var.get()),choices.get(self.b_var.get()),self.stage_var.get())

    def refresh_guide(self):
        page=self.tabs.index(self.tabs.select())
        self.guide_title,self.guide_reason,self.guide_button=self.hints[page]
        r=self.shown_result()
        if r:
            info=describe(r)
            action=info.action
            if action=="listen":
                saved=notes(self.project,r)
                if saved:
                    matched=saved[-1]["level_matched"]
                    info=Notice("Zapisano Twój wybór","Wynik dotyczy tej pary ustawień i miejsca odsłuchu." if matched else "Nie potwierdzono wyrównania głośności. Ogranicza to miarodajność porównania.",action,not matched)
        elif page==2:
            a,b,stage=self.pair()
            if len(self.project["configurations"])<2:
                info=Notice("Nazwij ustawienia A i B","Możesz porównać gotowe pomiary bez projektowania zwrotnicy.","preset")
            elif not self.project["sources"]:
                info=Notice("Wczytaj pomiary do porównania","Przypisz je do ustawień A i B w tym samym miejscu mikrofonu.","file")
            elif not a or not b or a==b:
                info=Notice("Wybierz dwa różne ustawienia","A jest odniesieniem. Wybierz ustawienie B.","pick")
            else:
                info=Notice("Porównaj poziomy dźwięku","Wybierz ten sam etap i miejsce mikrofonu dla obu ustawień.","compare")
        elif page==1:
            step=next_step(self.project)
            if not active_config(self.project) or not active_config(self.project)["console_confirmed"]:
                info=Notice("Sprawdź obecne ustawienie","Wpisz częstotliwość podziału, filtr i opóźnienia czterech wyjść z konsoli.","system")
            elif not self.project["sources"]:
                info=Notice("Potrzebne są pomiary bazowe","Wczytaj pomiary bez zwrotnicy i pomiary odniesienia.","measure")
            elif step.action=="standard":
                info=Notice("Możesz rozpocząć dobór","Sprawdź zakres poszukiwań w ustawieniach systemu.","standard")
            else:
                info=Notice("Przygotuj dane do obliczeń","Sprawdź kompletność pomiarów i zgodność ustawienia.","guide")
        elif not self.project["sources"]:
            info=Notice("Wczytaj zapisane pomiary","Wybierz plik z REW albo otwórz plan, jeśli chcesz uzupełnić sesję.","file")
        else:
            info=Notice("Sprawdź przypisania pomiarów","Wybierz pomiar i sprawdź, co grało oraz gdzie stał mikrofon.","mapping")
        name=info.action
        labels=dict(why="Pokaż powód",file="Wczytaj plik",guide="Pokaż kroki",standard="Znajdź ustawienia",
            measure="Przejdź do pomiarów",preset="Dodaj nazwę",pick="Wybierz B",compare="Porównaj poziomy",
            verify="Sprawdź ustawienie",listen="Twój odsłuch",choose="Pokaż warianty",system="Sprawdź ustawienie",
            design="Przejdź do doboru",retry="Pokaż szczegóły",source="Sprawdź przypisania",levels="Sprawdź poziomy",mapping="Opisz pomiary")
        self.hint_action=name
        self.guide_title.configure(text=("⚠  " if info.warn else "")+info.title)
        self.guide_reason.configure(text=info.reason)
        self.guide_button.configure(text=labels[name])
        if self.job and self.job.request["task"] in GROUPS[page]:
            self.guide_title.configure(text=NAMES[self.job.request["task"]])
            self.guide_reason.configure(text="Zadanie trwa. Możesz je przerwać w dolnym pasku.")
            self.guide_button.grid_remove()
        else:
            self.guide_button.grid()
        if not self.job:
            self.status.configure(text=NAMES[r["task"]] if r else "Projekt otwarty" if self.path else "Nowy projekt")
        self.resize_help()

    def follow(self):
        if self.job:return
        def mapping():
            sid=(self.shown_result() or {}).get("issue",{}).get("source_id")
            self.tabs.select(0)
            if sid:self.mapping(sid)
            elif self.traces.selection():self.mapping()
            elif self.traces.get_children():
                self.traces.selection_set(self.traces.get_children()[0])
                self.mapping()
        commands=dict(file=self.import_file,guide=self.guide_dialog,standard=lambda:self.start("standard"),
                      measure=lambda:self.tabs.select(0),preset=self.add_preset,pick=self.compare_combos[1].focus_set,
                      compare=self.compare,verify=lambda:self.start("verify"),listen=self.vote.focus_set,
                      choose=self.candidates.focus_set,system=self.system,design=lambda:self.tabs.select(1),
                      source=mapping,levels=lambda:self.system(1),mapping=mapping)
        commands.get(self.hint_action,self.explain)()

    def do_next(self):
        self.act(next_step(self.project))

    def act(self,step):
        if self.job:
            return
        action=step.action
        if action.startswith("system_"):
            self.system({"system_reference":0,"system_levels":1,"system_search":2}[action])
        elif action=="import":
            self.import_file()
        elif action=="trial_import":
            # Navigation only: importing a trial is not proof of success on hardware.
            self.project["ui"]["goal"]="compare"
            self.autosave()
            self.refresh_guide()
            self.tabs.select(0)
            self.import_file()
        elif action=="preset":
            self.add_preset()
        elif action=="mapping":
            self.tabs.select(0)
            self.mapping(step.source_id)
        elif action in ("check","verify","standard"):
            self.tabs.select(1 if action=="standard" else 0)
            self.start(action)
        elif action=="trial_help":
            self.guide_dialog("trial")
        elif action in ("check_help","verify_help"):
            self.guide_dialog(action.removesuffix("_help"))
        else:
            self.tabs.select({"measurements":0,"design_page":1,"design_result":1,"compare_page":2}.get(action,0))
            if action=="design_result":
                self.candidates.focus_set()

    def guide_dialog(self,key=None):
        win=self.dialog("Plan dojścia do dobrego brzmienia","1000x650")
        win.bind("<Escape>",lambda event:win.destroy())
        win.minsize(760,480)
        win.columnconfigure(1,weight=1)
        win.rowconfigure(1,weight=1)
        goals=ttk.Frame(win,padding=10)
        goals.grid(row=0,column=0,columnspan=2,sticky="ew")
        ttk.Label(goals,text="Cel pracy:",font=(self.font_family,10,"bold")).pack(side="left")
        goal=tk.StringVar(value=self.project["ui"].get("goal","design"))
        steps=[]
        listing=table(win,[("step","Twój plan",285),("state","Stan",130)],9)
        listing.grid(row=1,column=0,sticky="nsew",padx=(10,5))
        right=ttk.Frame(win,padding=10)
        right.grid(row=1,column=1,sticky="nsew")
        right.columnconfigure(0,weight=1)
        right.rowconfigure(2,weight=1)
        title=ttk.Label(right,font=(self.font_family,12,"bold"),wraplength=490)
        title.grid(row=0,column=0,sticky="ew")
        reason=ttk.Label(right,wraplength=490,justify="left")
        reason.grid(row=1,column=0,sticky="ew",pady=10)
        body_frame=ttk.Frame(right)
        body_frame.grid(row=2,column=0,sticky="nsew")
        body_frame.columnconfigure(0,weight=1)
        body_frame.rowconfigure(0,weight=1)
        body=tk.Text(body_frame,wrap="word",font=(self.font_family,10),padx=10,pady=10,relief="flat",width=45,height=14)
        body.grid(row=0,column=0,sticky="nsew")
        scroll=ttk.Scrollbar(body_frame,command=body.yview)
        scroll.grid(row=0,column=1,sticky="ns")
        body.configure(yscrollcommand=scroll.set)
        execute=ttk.Button(right,style="Primary.TButton")
        execute.grid(row=3,column=0,sticky="e",pady=(10,0))
        def show(event=None):
            ids=listing.selection()
            if not ids:
                return
            step=next(s for s in steps if s.key==ids[0])
            if step.action in ("check_help","verify_help"):
                step=copy.copy(step)
                step.action=step.action.removesuffix("_help")
                step.button="Sprawdź po poprawkach"
            heading,text=help_text(step.key)
            title.configure(text=heading)
            if step.key in ("check","verify"):
                run=current_run(self.project,step.key)
                if run:
                    step=copy.copy(step)
                    step.reason=describe(run).reason
            reason.configure(text=step.reason if len(step.reason)<260 else step.reason[:240]+"… Pełny opis poniżej.")
            body.configure(state="normal")
            body.delete("1.0","end")
            body.insert("1.0","Bieżący stan:\n"+step.reason+"\n\nInstrukcja:\n\n"+text)
            body.configure(state="disabled")
            body.yview_moveto(0)
            def proceed():
                win.destroy()
                self.act(step)
            execute.configure(text=step.button,command=proceed,state="disabled" if self.job else "normal")
        def fill(target=None):
            nonlocal steps
            steps=plan(self.project)
            if target and target not in [s.key for s in steps]:
                from rew_guidance import Step
                steps.append(Step(target,"Instrukcja próby" if target=="trial" else "Instrukcja pomiarów","review","Instrukcja jest planem; nie potwierdza wykonania pomiaru.","measurements","Przejdź do pomiarów"))
            listing.delete(*listing.get_children())
            for s in steps:
                listing.insert("","end",iid=s.key,values=(s.title,{"done":"Zapisane / sprawdzone","todo":"Do zrobienia","review":"Do oceny"}[s.state]))
            selected=target or next_step(self.project).key
            listing.selection_set(selected)
            listing.see(selected)
            show()
        def set_goal():
            self.project["ui"]["goal"]=goal.get()
            self.autosave()
            self.refresh_guide()
            fill()
        for text,value in (("Dobrać połączenie kolumn i subów","design"),("Porównać gotowe pomiary / sesje Dirac","compare")):
            ttk.Radiobutton(goals,text=text,value=value,variable=goal,command=set_goal,state="disabled" if self.job else "normal").pack(side="left",padx=8)
        listing.bind("<<TreeviewSelect>>",show)
        right.bind("<Configure>",lambda e:(title.configure(wraplength=max(250,e.width-25)),reason.configure(wraplength=max(250,e.width-25))))
        ttk.Button(win,text="Zamknij plan",command=win.destroy).grid(row=2,column=0,columnspan=2,sticky="e",padx=10,pady=8)
        fill(key)

    def add_preset(self):
        if self.job:
            return
        win=self.dialog("Nazwij ustawienie do porównania","570x235")
        panel=ttk.Frame(win,padding=14)
        panel.pack(fill="both",expand=True)
        panel.columnconfigure(1,weight=1)
        ttk.Label(panel,text="Dodaj nazwę, np. Obecna sesja C268 lub Nowa sesja C268.\nNazwa służy do przypisania pomiarów; nie potwierdza ustawień DSP.",wraplength=520).grid(row=0,column=0,columnspan=2,sticky="w",pady=(0,8))
        name=field(panel,1,"Nazwa ustawienia")
        def commit():
            if not name.get().strip():
                messagebox.showinfo("Nazwa","Wpisz nazwę, którą rozpoznasz podczas porównania.",parent=win)
                return
            put_measurement_preset(self.project,name.get())
            self.autosave()
            self.refresh()
            win.destroy()
        ttk.Button(panel,text="Dodaj ustawienie",command=commit).grid(row=2,column=1,sticky="e",pady=12)

    def check_selected(self,event=None):
        ids=self.check_table.selection()
        self.set_check_note(self.check_messages.get(ids[0],"") if ids else "")
        sid=getattr(self,"checked_sources",{}).get(ids[0]) if ids else None
        if sid and sid in self.source_ids:
            self.source_filter.current(self.source_ids.index(sid))
            self.show_source()

    def set_check_note(self,text):
        self.check_note.configure(state="normal")
        self.check_note.delete("1.0","end")
        self.check_note.insert("1.0",text)
        self.check_note.configure(state="disabled")
        self.check_note.yview_moveto(0)

    def step_changed(self,event=None):
        self.dismiss_view()
        self.project["ui"]["step"]=self.tabs.index(self.tabs.select())
        if self.project["ui"]["step"] in (1,2):
            self.project["ui"]["goal"]="compare" if self.project["ui"]["step"]==2 else "design"
        self.refresh_guide()
        if self.path:
            self.autosave()

    def save(self,as_new=False):
        if as_new or self.path is None:
            path=filedialog.asksaveasfilename(parent=self,initialfile="projekt.rewdo.json",defaultextension=".json",filetypes=[("Projekt REWDO","*.json")])
            if not path:
                return
        else:
            path=self.path
        try:
            target=io_path(path)
            save_project(target,self.project)
            self.path=target
            self.status.configure(text="Zapisano projekt. Pliki źródłowe pozostają w swoich lokalizacjach.")
        except Exception as exc:
            messagebox.showerror("Zapis projektu",str(exc),parent=self)

    def new(self):
        if self.job:
            return
        self.autosave()
        if self.api:self.api.close(force=True)
        self.project,self.path,self.latest=new_project(),None,None
        self.refresh()
        self.tabs.select(0)

    def open(self):
        if self.job:
            return
        path=filedialog.askopenfilename(parent=self,filetypes=[("Projekt REWDO","*.json")])
        if path:
            try:
                loaded=load_project(path)
                if not self.path or self.path.resolve()!=io_path(path).resolve():self.autosave()
                if self.api:self.api.close(force=True)
                self.project,self.path,self.latest=loaded,io_path(path),None
                self.refresh()
                self.tabs.select(loaded["ui"]["step"])
            except Exception as exc:
                messagebox.showerror("Projekt",str(exc),parent=self)

    def choices(self):
        labels={}
        for c in self.project["configurations"]:
            base=c["label"]+f" · wersja {c['version']}"
            label=base
            index=2
            while label in labels:
                label=f"{base} ({index})"
                index+=1
            labels[label]=c["key"]
        return labels

    def config_label(self,key):
        return next((c["label"]+f" · v{c['version']}" for c in self.project["configurations"] if c["key"]==key),"nieprzypisane")

    @staticmethod
    def fmt(value):
        return "—" if value is None else f"{value:+.2f}"

    def refresh(self):
        c=active_config(self.project)
        self.dismiss_view()
        self.header.configure(text=self.project["name"])
        self.ref_label.configure(text=self.config_label(c["key"]) if c else "")
        selected=self.filter_id()
        self.source_ids=[None]+[s["id"] for s in self.project["sources"]]
        self.source_filter.configure(values=["Wszystkie źródła"]+[self.source_title(i,s) for i,s in enumerate(self.project["sources"],1)])
        self.source_filter.current(self.source_ids.index(selected) if selected in self.source_ids else 0)
        self.show_source()
        choices=self.choices()
        for combo in self.compare_combos:
            combo["values"]=list(choices)
        for field_name,var in (("compare_a",self.a_var),("compare_b",self.b_var)):
            saved=self.project["ui"].get(field_name)
            if saved:
                var.set(next((label for label,key in choices.items() if key==saved),""))
        self.stage_var.set(self.project["ui"].get("compare_stage","Po Dirac"))
        if self.a_var.get() not in choices:
            self.a_var.set(next((n for n,k in choices.items() if k==self.project["active_configuration"]),next(iter(choices),"")))
        if self.b_var.get() not in choices:
            self.b_var.set(next((n for n in choices if n!=self.a_var.get()),""))
        self.gain_label.configure(text="Poziom subów [dB L/R]: "+" · ".join(k+" "+"/".join(self.fmt(v[s]) for s in ("L","R")) for k,v in self.project["gains"].items())+" — edycja: Mój system")
        self.candidates.delete(*self.candidates.get_children())
        if c and c["console_confirmed"]:
            self.candidates.insert("","end",iid="reference",values=(c["label"],"Wpis z konsoli"))
        self.export_button.pack_forget()
        self.design_result,self.compare_result=None,None
        self.time_result=None
        if self.time_window and self.time_window.winfo_exists():
            self.time_window.close()
        if self.full_window and self.full_window.winfo_exists():
            self.full_window.close()
        self.comparison.delete(*self.comparison.get_children())
        self.design_summary.configure(text="")
        self.measure_result=None
        self.compare_summary.configure(text="")
        self.measure_summary.configure(text="")
        self.check_table.delete(*self.check_table.get_children())
        self.check_messages={}
        self.set_check_note("")
        self.choice.set("")
        self.note.set("")
        self.matched.set(False)
        for frame in (self.design_plot,self.compare_plot):
            self.plot(frame,[],"")
        for page,tasks in enumerate(GROUPS):
            r=next((r for r in reversed(self.project["runs"]) if r.get("task") in tasks),None)
            if fits(self.project,r,page,self.pair()) and r.get("status")!="running":
                self.present(r)
        self.layout_results()
        self.refresh_guide()

    def layout_results(self):
        def show(widget,condition):
            if condition:
                widget.grid()
            else:
                widget.grid_remove()
        sources=bool(self.project["sources"])
        show(self.empty,not sources)
        show(self.row_files,sources or self.measure_result is not None)
        for w in (self.traces.container,self.measure_actions):
            show(w,sources)
        if sources and not self.source_filter.winfo_manager():self.source_filter.pack(side="right",expand=True,fill="x",padx=5)
        if not sources:self.source_filter.pack_forget()
        for w in (self.source_btn,self.file_btn,self.recheck):
            if sources and not w.winfo_manager():w.pack(side="left",padx=4)
            if not sources:w.pack_forget()
        for w in (self.check_table.container,self.check_note.master):
            show(w,self.check_table.get_children())
        for w in (self.measure_summary,self.design_summary,self.compare_summary,self.candidate_note):
            show(w,w.cget("text"))
        if self.design_result and self.design_result.get("status")=="no_candidate":
            self.design_summary.grid_remove()
        show(self.design_help,not active_config(self.project) and not self.design_result)
        show(self.candidates.container,self.candidates.get_children())
        show(self.design_plot,self.design_plot.winfo_children())
        show(self.compare_help,not self.choices())
        show(self.pair_row,self.choices())
        show(self.compare_actions,self.choices())
        show(self.comparison.container,self.comparison.get_children())
        show(self.compare_plot,self.compare_plot.winfo_children())
        show(self.listen_row,self.compare_result and self.compare_result.get("status")=="ok")

    def filter_id(self):
        i=self.source_filter.current()
        return self.source_ids[i] if 0<=i<len(self.source_ids) else None

    @staticmethod
    def source_title(i,s):
        state="przypisano" if s["mapping_confirmed"] else "sprawdź przypisania"
        return f'{i}. {s["name"]} · pomiary {len(s["traces"])} · {state}'

    def trace_info(self,event=None):
        rows=self.traces.selection()
        sid=rows[0].rsplit(":",1)[0] if rows else self.filter_id()
        text=""
        for i,s in enumerate(self.project["sources"],1):
            if s["id"]==sid:
                text=self.source_title(i,s)
                if s.get("path"):text+=" · "+str(Path(s["path"]).parent)
                break
        self.source_info.configure(text=text)
        if text:self.source_info.grid()
        else:self.source_info.grid_remove()

    def show_source(self,event=None):
        chosen=self.filter_id()
        prior=self.traces.selection()
        self.traces.delete(*self.traces.get_children())
        for s in self.project["sources"]:
            if chosen and s["id"]!=chosen:continue
            for i,t in enumerate(s["traces"]):
                parts=t["role"].split()
                channel=parts[0] if parts and parts[0] in ("L","R","L+R") else "nieustalony"
                element={"main":"Kolumna","sub":"Subwoofer","sum":"Suma"}.get(parts[-1],"Suma stereo" if channel=="L+R" else "nieustalony")
                self.traces.insert("","end",iid=f"{s['id']}:{i}",values=(s["name"],t["name"],self.config_label(t["preset"] or s["configuration"]),element if t["role"]!="Nieprzypisany" else "Poza przypisaniem",channel,t["microphone"] or "nieustalona",stage_label(t["stage"])))
        rows=self.traces.get_children()
        if prior and prior[0] in rows:self.traces.selection_set(prior[0])
        elif chosen and rows:self.traces.selection_set(rows[0])
        self.trace_info()

    def selected_source(self):
        ids=self.traces.selection()
        if not ids:
            if self.filter_id():
                return next(s for s in self.project["sources"] if s["id"]==self.filter_id())
            messagebox.showinfo("Pomiary","Wybierz źródło lub zaznacz pomiar w tabeli.",parent=self)
            return None
        return next(s for s in self.project["sources"] if s["id"]==ids[0].rsplit(":",1)[0])

    def import_file(self):
        path=filedialog.askopenfilename(parent=self,title="Wczytaj pomiary",filetypes=[("MDAT / REW API JSON","*.mdat *.json")])
        if path:
            self.start("import",{"path":path})

    def locate(self):
        s=self.selected_source()
        if s and not self.job:
            path=filedialog.askopenfilename(parent=self,title="Wskaż ten sam plik w nowej lokalizacji")
            if path:
                try:
                    candidate=copy.deepcopy(self.project)
                    relocate(next(x for x in candidate["sources"] if x["id"]==s["id"]),path)
                    self.store_edit(candidate)
                    self.refresh()
                except (ValueError,OSError) as exc:
                    messagebox.showerror("Tożsamość pliku",str(exc),parent=self)

    def detach_source(self):
        if self.job:
            return
        source=self.selected_source()
        if source and messagebox.askyesno("Odłącz plik",f"Odłączyć {source['name']} z tego projektu?\n\nPlik pozostanie na dysku. Zależne wyniki wymagają ponownego sprawdzenia.",parent=self):
            candidate=copy.deepcopy(self.project)
            candidate["sources"]=[s for s in candidate["sources"] if s["id"]!=source["id"]]
            changed(candidate)
            try:self.store_edit(candidate)
            except (ValueError,OSError) as exc:
                messagebox.showerror("Nie odłączono pliku",str(exc),parent=self)
                return
            self.refresh()

    def dialog(self,title,size):
        win=tk.Toplevel(self)
        win.title(title)
        width,height=map(int,size.split("x"))
        win.geometry(f"{min(int(width*self.ui_scale),self.winfo_screenwidth()-50)}x{min(int(height*self.ui_scale),self.winfo_screenheight()-70)}")
        win.transient(self)
        win.grab_set()
        return win

    def store_edit(self,project):
        target=self.path or user_dir()/"projekty"/project["id"]/"projekt.rewdo.json"
        save_project(target,project)
        self.project,self.path=project,target

    def system(self,section=0):
        if self.job:
            return
        win=self.dialog("Mój system","850x710")
        win.columnconfigure(0,weight=1)
        win.rowconfigure(0,weight=1)
        book=ttk.Notebook(win)
        book.grid(row=0,column=0,sticky="nsew",padx=12,pady=12)
        panels=[]
        canvases=[]
        for name in ("Obecne ustawienie","Poziomy subwooferów","Zakres szukania","Opis toru"):
            holder=ttk.Frame(book)
            holder.columnconfigure(0,weight=1)
            holder.rowconfigure(0,weight=1)
            canvas=tk.Canvas(holder,highlightthickness=0,background=self.paper)
            canvas.grid(row=0,column=0,sticky="nsew")
            scrollbar=ttk.Scrollbar(holder,command=canvas.yview)
            scrollbar.grid(row=0,column=1,sticky="ns")
            canvas.configure(yscrollcommand=scrollbar.set)
            frame=ttk.Frame(canvas,padding=12)
            item=canvas.create_window((0,0),window=frame,anchor="nw")
            frame.bind("<Configure>",lambda e,cv=canvas:cv.configure(scrollregion=cv.bbox("all")))
            canvas.bind("<Configure>",lambda e,cv=canvas,it=item:cv.itemconfigure(it,width=e.width))
            frame.columnconfigure(1,weight=1)
            book.add(holder,text=name)
            panels.append(frame)
            canvases.append(canvas)
        book.select(section)
        def wheel(event):
            direction=(-1 if event.num==4 else 1) if getattr(event,"num",None) in (4,5) else -int(event.delta/120)
            canvases[book.index(book.select())].yview_scroll(direction,"units")
        win.bind("<MouseWheel>",wheel)
        win.bind("<Button-4>",wheel)
        win.bind("<Button-5>",wheel)
        c=active_config(self.project)
        ref=panels[0]
        choices={"Nie wybrano":"",**self.choices()}
        history=field(ref,0,"Zapisane ustawienia",next((n for n,k in choices.items() if c and k==c["key"]),"Nie wybrano"),choices)
        def store(p):
            try:
                self.store_edit(p)
            except (OSError,ValueError) as exc:
                messagebox.showerror("Nie zapisano ustawień",str(exc),parent=win)
                return
            self.refresh()
            win.destroy()
        def activate():
            key=choices.get(history.get())
            if key:
                p=copy.deepcopy(self.project)
                p["active_configuration"]=key
                changed(p)
                store(p)
        ttk.Button(ref,text="Użyj wybranej wersji",command=activate).grid(row=1,column=1,sticky="w",pady=5)
        label=field(ref,2,"Nazwa",c["label"] if c else "Moje ustawienie")
        titles=dict(fc="Podział [Hz]",filter="Rodzina filtra",l_main_ms="Lewa kolumna [ms]",r_main_ms="Prawa kolumna [ms]",l_sub_ms="Lewy subwoofer [ms]",r_sub_ms="Prawy subwoofer [ms]")
        variables={key:field(ref,row,title,c["settings"][key] if c else "BW48" if key=="filter" else "",
                             ("BW48","LR48","BW24","LR24") if key=="filter" else None)
                   for row,(key,title) in enumerate(titles.items(),3)}
        verified=bool(c and c["console_confirmed"])
        confirmed=tk.BooleanVar(value=verified)
        polarity=tk.BooleanVar(value=verified)
        version=f'{c["label"]} · wersja {c["version"]}' if c else "Nowe ustawienie"
        state=tk.StringVar(value=version+(" · potwierdzone w konsoli miniDSP" if verified else " · bez potwierdzenia"))
        ttk.Label(ref,textvariable=state,wraplength=620).grid(row=9,column=0,columnspan=2,sticky="w",pady=6)
        def reset_consent(*args):
            confirmed.set(False)
            polarity.set(False)
            state.set("Zmienione ustawienie · sprawdź wartości w konsoli miniDSP.")
        for var in variables.values():var.trace_add("write",reset_consent)
        for row,(title,var) in enumerate((("Sprawdziłem wartości w konsoli miniDSP",confirmed),
                                         ("Polaryzacja w obu kanałach jest wyłączona (OFF/OFF)",polarity)),10):
            ttk.Checkbutton(ref,text=title,variable=var).grid(row=row,column=0,columnspan=2,sticky="w",pady=3)
        ttk.Label(ref,text="Zmiana parametrów tworzy nową wersję. Zgodność z pomiarem sprawdzisz osobno.",
                  wraplength=630).grid(row=12,column=0,columnspan=2,sticky="w",pady=5)
        def measurement_preset():
            p=copy.deepcopy(self.project)
            put_measurement_preset(p,label.get())
            store(p)
        ttk.Button(ref,text="Dodaj samą nazwę do porównania",command=measurement_preset).grid(row=13,column=0,columnspan=2,sticky="w",pady=6)
        gains={}
        panel=panels[1]
        ttk.Label(panel,text="Wpisz cyfrowe poziomy subwooferów w miniDSP. Pomiń pokrętła REL i głośność główną.",wraplength=690).grid(row=0,column=0,columnspan=4,pady=(0,10),sticky="w")
        for col,title in enumerate(("Kiedy","Lewy [dB]","Prawy [dB]","Źródło wartości")):
            ttk.Label(panel,text=title).grid(row=1,column=col,padx=5,sticky="w")
        for row,(key,title) in enumerate((("raw","Pomiar bez zwrotnicy DSP"),("dirac","Pomiar Dirac"),("listening","Odsłuch")),2):
            ttk.Label(panel,text=title).grid(row=row,column=0,padx=5,pady=8,sticky="w")
            gains[key]={}
            for col,f in enumerate(("L","R","origin"),1):
                value=self.project["gains"][key][f]
                var=tk.StringVar(value="" if value is None else value)
                gains[key][f]=var
                ttk.Entry(panel,textvariable=var,width=10 if f!="origin" else 30).grid(row=row,column=col,padx=5,sticky="ew")
        ttk.Label(panel,text="Puste pole oznacza brak danych. Możesz zapisać różne poziomy dla obu stron. Dobór zwrotnicy wymaga jednakowego poziomu. Po zmianie sprawdź ustawienia pomiarem.",wraplength=680).grid(row=6,column=0,columnspan=4,pady=20,sticky="w")
        search={key:field(panels[2],row,title,self.project["analysis"][key]) for row,(key,title) in enumerate((("fc_low","Od [Hz]"),("fc_high","Do [Hz]"),("fc_step","Krok [Hz]")))}
        search_ok=tk.BooleanVar(value=self.project["analysis"]["confirmed"])
        for var in search.values():var.trace_add("write",lambda *_:search_ok.set(False))
        ttk.Checkbutton(panels[2],text="Akceptuję zakres poszukiwania BW48/LR48",variable=search_ok).grid(row=3,column=0,columnspan=2,pady=10)
        ttk.Label(panels[2],text="Własna zwrotnica rozwija sekcje fc/Q wokół baz z tego zakresu.\nAll-pass i korekcja empiryczna pozostają wyłączone.").grid(row=4,column=0,columnspan=2,sticky="w",pady=8)
        system={key:field(panels[3],row,title,self.project["system"].get(key)) for row,(key,title) in enumerate((("speakers","Kolumny"),("subs","Subwoofery"),("dsp","DSP"),("dirac_low","Dolna kurtyna [Hz]"),("dirac_high","Górna kurtyna [Hz]")))}
        project_name=field(panels[3],5,"Nazwa projektu",self.project["name"])
        def commit():
            try:
                p=copy.deepcopy(self.project)
                page=1
                for state,fields in gains.items():
                    title={"raw":"Pomiar bazowy","dirac":"Pomiar Dirac","listening":"Odsłuch"}[state]
                    p["gains"][state]={f:(v.get().strip() if f=="origin" else number(v.get(),title+" · "+("lewy" if f=="L" else "prawy"),low=-60,high=12) if v.get().strip() else None) for f,v in fields.items()}
                page=2
                for k,v in search.items():
                    p["analysis"][k]=number(v.get(),{"fc_low":"Od","fc_high":"Do","fc_step":"Krok"}[k],low=.5 if k=="fc_step" else 20,high=20 if k=="fc_step" else 200)
                if p["analysis"]["fc_low"]>p["analysis"]["fc_high"]:
                    raise ValueError("Koniec zakresu jest niższy niż początek.")
                p["analysis"]["confirmed"]=search_ok.get()
                page=3
                for k,v in system.items():
                    p["system"][k]=(number(v.get(),"Dolna kurtyna" if k=="dirac_low" else "Górna kurtyna",low=0,high=24000) if v.get().strip() else None) if k.startswith("dirac_") else v.get().strip()
                p["name"]=project_name.get().strip() or "Mój system"
                page=0
                values={k:v.get() for k,v in variables.items()}
                if confirmed.get()!=polarity.get():
                    raise ValueError("Potwierdź obie pozycje albo odznacz obie, aby zapisać bez potwierdzenia.")
                populated=any(v.strip() for k,v in values.items() if k!="filter")
                if populated or confirmed.get() or (c and c["settings"]["fc"] is not None):
                    parsed={k:v if k=="filter" else number(v,titles[k],low=20 if k=="fc" else 0,
                            high=200 if k=="fc" else 30) for k,v in values.items()}
                    if c and all(parsed[k]==c["settings"][k] for k in parsed) and c["console_confirmed"]==confirmed.get():
                        next(x for x in p["configurations"] if x["key"]==c["key"])["label"]=label.get().strip() or c["label"]
                    else:
                        put_config(p,values,label.get(),console_confirmed=confirmed.get(),parent=c["key"] if c else None)
                elif c:
                    next(x for x in p["configurations"] if x["key"]==c["key"])["label"]=label.get().strip() or c["label"]
                if fingerprint(p)!=fingerprint(self.project):
                    changed(p)
                store(p)
            except ValueError as exc:
                book.select(page)
                messagebox.showerror("Ustawienia",str(exc),parent=win)
        ttk.Button(win,text="Zapisz ustawienia",style="Primary.TButton",command=commit).grid(row=1,column=0,sticky="e",padx=12,pady=(0,12))

    def mapping(self,source_id=None):
        if self.job:
            return
        source=next((s for s in self.project["sources"] if s["id"]==source_id),None) if source_id else self.selected_source()
        if not source:
            return
        win=self.dialog("Opisz pomiary — "+source["name"],"1070x730")
        win.columnconfigure(0,weight=1)
        win.rowconfigure(1,weight=1)
        top=ttk.Frame(win,padding=8)
        top.grid(row=0,column=0,sticky="ew")
        top.columnconfigure(1,weight=1)
        choices={"Nieprzypisane":"",**self.choices()}
        stage=field(top,0,"Kiedy wykonano pomiary?",stage_label(source["stage"]),STAGE_LABELS.values())
        preset=field(top,1,"Ustawienie dla całego pliku",next((n for n,k in choices.items() if k==source["configuration"]),"Nieprzypisane"),choices)
        summary=ttk.Label(top,wraplength=855)
        summary.grid(row=2,column=0,columnspan=2,sticky="w",pady=4)
        t=table(win,[("name","Nazwa w REW",185),("hint","Rozpoznano",215),("role","Twój wybór",240),("mic","Miejsce mikrofonu",165),("preset","Ustawienie",140),("stage","Etap",132)],5)
        t.grid(row=1,column=0,sticky="nsew",padx=8)
        for key in ("hint","role"):
            t.column(key,minwidth=int((215 if key=="hint" else 240)*self.ui_scale))
        drafts=copy.deepcopy(source["traces"])
        initial=source.get("checks",{}).get("initial_roles",{})
        hints=[initial.get(r.get("id"),None if source["mapping_confirmed"] else r["role"]) for r in drafts]
        editing=None
        def conflict(i):
            return hints[i] not in (None,"Nieprzypisany",drafts[i]["role"]) and drafts[i]["role"]!="Nieprzypisany"
        def show_row(i):
            r=drafts[i]
            values=(r["name"],ROLE_LABELS.get(hints[i],"Brak danych"),
                    ("⚠ " if conflict(i) else "")+ROLE_LABELS.get(r["role"],r["role"]),
                    r["microphone"],self.config_label(r["preset"]),stage_label(r["stage"]))
            if t.exists(str(i)):t.item(str(i),values=values)
            else:t.insert("","end",iid=str(i),values=values)
        for i in range(len(drafts)):show_row(i)
        edit=ttk.Frame(win,padding=8)
        edit.grid(row=2,column=0,sticky="ew")
        role,mic,trace_preset,trace_stage=tk.StringVar(value=ROLE_LABELS["Nieprzypisany"]),tk.StringVar(),tk.StringVar(value="Nieprzypisane"),tk.StringVar(value=stage_label(source["stage"]))
        for col,caption in enumerate(("Co grało podczas pomiaru?","Gdzie stał mikrofon?","Które ustawienie?","Kiedy zmierzono?")):
            ttk.Label(edit,text=caption).grid(row=0,column=col,sticky="w",padx=3)
        for col,var,vals,width in ((0,role,ROLE_LABELS.values(),26),(1,mic,None,22),(2,trace_preset,choices,26),(3,trace_stage,STAGE_LABELS.values(),23)):
            w=ttk.Entry(edit,textvariable=var,width=width) if vals is None else ttk.Combobox(edit,textvariable=var,values=list(vals),state="readonly",width=width)
            edit.columnconfigure(col,weight=1)
            w.configure(width=12)
            w.grid(row=1,column=col,padx=3,sticky="ew")
        def preview(*args):
            if editing is None:return
            old=source["traces"][editing]
            approved=ROLE_LABELS[old["role"]] if source["mapping_confirmed"] else "jeszcze nie potwierdzono"
            hint=ROLE_LABELS.get(hints[editing],"brak danych")
            warn=hints[editing] not in (None,"Nieprzypisany") and role.get() not in (hint,ROLE_LABELS["Nieprzypisany"])
            summary.configure(text=f'{editing+1}. {old["name"]}   ·   Zatwierdzono — {approved}'+
                              ("   ·   ⚠ Wybór różni się od rozpoznanej roli." if warn else ""))
        role.trace_add("write",preview)
        def apply_one():
            if editing is None:return
            drafts[editing].update(role=next(k for k,v in ROLE_LABELS.items() if v==role.get()),
                microphone=mic.get().strip(),preset=choices[trace_preset.get()],stage=stage_value(trace_stage.get()))
            show_row(editing)
        def selected(event=None,force=False):
            nonlocal editing
            ids=t.selection()
            if not ids:return
            index=int(ids[0])
            if not force:
                if index==editing:return
                apply_one()
            editing=index
            r=drafts[index]
            role.set(ROLE_LABELS.get(r["role"],ROLE_LABELS["Nieprzypisany"]))
            mic.set(r["microphone"])
            trace_stage.set(stage_label(r["stage"]))
            trace_preset.set(next((n for n,k in choices.items() if k==r["preset"]),"Nieprzypisane"))
        t.bind("<<TreeviewSelect>>",selected)
        def apply_all():
            apply_one()
            for i,r in enumerate(drafts):
                r.update(microphone=mic.get().strip(),preset=choices[preset.get()],stage=stage_value(stage.get()))
                show_row(i)
            selected(force=True)
        ttk.Button(edit,text="Zastosuj do pomiaru",command=apply_one).grid(row=2,column=0,sticky="w",padx=3,pady=6)
        ttk.Button(edit,text="Użyj etapu, ustawienia i miejsca dla wszystkich pomiarów",command=apply_all).grid(row=2,column=1,columnspan=3,sticky="w",pady=6)
        checks=ttk.Frame(win,padding=8)
        checks.grid(row=3,column=0,sticky="ew")
        raw,same=tk.BooleanVar(value=source["raw_confirmed"]),tk.BooleanVar(value=source["session_confirmed"])
        ttk.Checkbutton(checks,text="Wyłączono Dirac, PEQ i zwrotnicę w miniDSP; opóźnienia 0 ms, polaryzacja OFF.\nREL 120 Hz. W REW użyto wspólnego sygnału odniesienia czasu.",variable=raw).grid(row=0,column=0,columnspan=3,sticky="w")
        ttk.Checkbutton(checks,text="Te same urządzenia, głośność główna i miejsce mikrofonu co przy pomiarach bez zwrotnicy.\nZmieniono tylko opisane ustawienia.",variable=same).grid(row=1,column=0,columnspan=3,sticky="w")
        timing=tk.BooleanVar(value=source.get("timing_confirmed",False))
        ttk.Checkbutton(checks,text="Ten sam sposób wyznaczania czasu w REW; mikrofon nie zmieniał miejsca między powtórzeniami",variable=timing).grid(row=2,column=0,columnspan=3,sticky="w")
        levels={"Nie ustalono":"","Pomiar bez zwrotnicy DSP":"raw","Pomiar Dirac":"dirac","Odsłuch":"listening"}
        level=field(checks,3,"Poziom subów w tej sesji",next(k for k,v in levels.items() if v==source["gain_state"]),levels)
        def commit():
            apply_one()
            changes=[f'{i+1}. {r["name"]} — {ROLE_LABELS[r["role"]]}' for i,r in enumerate(drafts)
                     if conflict(i) and source["traces"][i]["role"]!=r["role"]]
            if changes and not messagebox.askyesno("Sprawdź zmianę roli",
                    "Wybór różni się od rozpoznanej roli. Czy potwierdzasz zmianę?\n"+"\n".join(changes),parent=win):return
            updates=dict(traces=drafts,stage=stage_value(stage.get()),configuration=choices[preset.get()],raw_confirmed=raw.get(),session_confirmed=same.get(),timing_confirmed=timing.get(),gain_state=levels[level.get()],mapping_confirmed=True)
            candidate=copy.deepcopy(self.project)
            target=next(x for x in candidate["sources"] if x["id"]==source["id"])
            target.update(updates)
            if not source["mapping_confirmed"] and not initial:
                target.setdefault("checks",{})["initial_roles"]={r["id"]:r["role"] for r in source["traces"] if r.get("id")}
            changed(candidate)
            try:self.store_edit(candidate)
            except (OSError,ValueError) as exc:
                messagebox.showerror("Nie zapisano przypisań",str(exc),parent=win)
                return
            source.update(target)
            self.project["sources"][self.project["sources"].index(target)]=source
            self.refresh()
            win.destroy()
            self.start("check")
        ttk.Button(checks,text="Potwierdź przypisanie i sprawdź",style="Primary.TButton",command=commit).grid(row=4,column=0,columnspan=3,sticky="e",pady=6)
        if drafts:
            rows=self.traces.selection()
            index=rows[0].rsplit(":",1)[1] if rows and rows[0].rsplit(":",1)[0]==source["id"] else "0"
            t.selection_set(index)
            t.see(index)
            selected()

    def open_plan(self):
        if self.job or self.api:return
        if self.plan_dialog:
            self.plan_dialog.window.lift()
            return
        from rew_plan_gui import PlanDialog
        self.plan_dialog=PlanDialog(self)

    def api_dialog(self):
        if self.plan_dialog:return
        if self.job:
            return
        if self.api:
            self.api.window.lift()
            return
        from rew_monitor_gui import MonitorDialog
        self.api=MonitorDialog(self)

    def set_busy(self,busy):
        for widget in self.busy_widgets:
            widget.configure(state="disabled" if busy else "readonly" if isinstance(widget,ttk.Combobox) else "normal")
        self.stop.configure(state="normal" if busy else "disabled")
        if busy:self.stop.grid()
        else:self.stop.grid_remove()

    def start(self,task,args=None):
        if self.job:
            return
        try:
            self.dismiss_view()
            self.autosave()
            directory=self.path.parent/"przebiegi"/(task+"_"+time.strftime("%Y%m%d_%H%M%S")+"_"+uid()[:6])
            request={"project":copy.deepcopy(self.project),"out":str(directory),"task":task,"args":args or {}}
            self.log,self.started,self.stage=[],time.monotonic(),"Rozpoczynanie…"
            self._stopping=False
            self.set_busy(True)
            self.export_button.pack_forget()
            if task in ("standard","custom"):
                self.design_result=None
                for row in self.candidates.get_children():
                    if row!="reference":
                        self.candidates.delete(row)
                self.plot(self.design_plot,[],"")
            if task in GROUPS[0]:
                self.measure_result=None
                self.measure_summary.configure(text="")
                self.check_table.delete(*self.check_table.get_children())
                self.set_check_note("")
            if task in GROUPS[1]:
                self.design_summary.configure(text="")
                self.candidate_note.configure(text="")
            if task in GROUPS[2]:
                self.invalidate_comparison(persist=False)
            if task=="time_compare":self.time_result=None
            self.layout_results()
            self.job=ProcessJob(request,directory)
            self.refresh_guide()
            self.job.start()
        except Exception as exc:
            self.job=None
            self.set_busy(False)
            failure={"task":task,"run_id":uid(),"status":"error","message":str(exc),
                     "fingerprint":fingerprint(self.project),"candidates":[]}
            if task in GROUPS[2]:
                failure["full_request" if task=="full_compare" else "comparison_request"]=args or {}
            self.project["runs"].append(failure)
            self.present(failure)
            try:self.autosave()
            except (OSError,ValueError):self.status.configure(text="Nie zapisano próby. Sprawdź folder projektu.")
            messagebox.showerror("Nie uruchomiono","Zadanie nie wystartowało. Sprawdź dane i folder projektu.",parent=self)

    def poll(self):
        if self.job:
            while True:
                try:
                    event=self.job.events.get_nowait()
                except queue.Empty:
                    break
                if event["type"]=="stage":
                    self.stage=event["message"]
                elif event["type"]=="log":
                    self.log=(self.log+[event["message"]])[-1500:]
                elif event["type"]=="done":
                    result=event["result"] or {"status":"error","message":"Proces nie zwrócił wyniku.","candidates":[]}
                    result.setdefault("task",self.job.request["task"])
                    if result["task"]=="time_compare":
                        result.setdefault("time_request",copy.deepcopy(self.job.request.get("args",{})))
                    if result["task"]=="full_compare":
                        result.setdefault("full_request",copy.deepcopy(self.job.request.get("args",{})))
                    request=self.job.request
                    result["directory"]=str(self.job.directory)
                    result.setdefault("run_id",self.job.directory.name)
                    result.setdefault("fingerprint",fingerprint(request["project"]))
                    if self.log:result["process_log"]=list(self.log)
                    if result["task"]=="compare":result.setdefault("comparison_request",request["args"])
                    stale=(request["project"]["id"]!=self.project["id"] or result["task"]!=request["task"]
                           or fingerprint(request["project"])!=fingerprint(self.project)
                           or result["fingerprint"]!=fingerprint(self.project))
                    window={"full_compare":self.full_window,"time_compare":self.time_window}.get(request["task"])
                    if request["task"] in ("time_compare","full_compare"):
                        request_key="time_request" if request["task"]=="time_compare" else "full_request"
                        saved=self.project["ui"].get("time_comparison" if request_key=="time_request" else "full_comparison",{})
                        stale=stale or result.get(request_key)!=request["args"] or any(saved.get(k)!=v for k,v in request["args"].items())
                        if window and window.winfo_exists():
                            stale=stale or window.request()!=request["args"]
                    if request["task"] in GROUPS[2]:
                        stale=stale or not fits(self.project,result,2,self.pair())
                    self.job=None
                    self.set_busy(False)
                    if stale:
                        self.refresh_guide()
                        if window and window.winfo_exists():window.close()
                        self.stage="Wybór zmienił się w czasie obliczeń. Pominięto wcześniejszy wynik."
                        self.status.configure(text=self.stage)
                        break
                    if result["task"]=="api_import":
                        from rew_monitor_gui import show_text, report_text
                        if not self.api or self.api.project_id != self.project["id"]:
                            self.stage="Wynik dotyczy poprzedniej sesji. Nie dodano pomiarów."
                            break
                        if result["status"]!="ok":
                            self.api.failed(result["message"])
                            if result.get("session_report"):
                                show_text(self.api.window,"Kontrola pomiarów",report_text(result["session_report"]))
                            break
                    if result["status"]=="ok" and "source" in result:
                        if not any(s["sha256"]==result["source"]["sha256"] for s in self.project["sources"]):
                            self.project["sources"].append(result["source"])
                            changed(self.project)
                        self.source_filter.current(0)
                        self.refresh()
                        self.tabs.select(0)
                        try:
                            self.autosave()
                        except (OSError,ValueError) as exc:
                            self.stage="Nie zapisano projektu. Zapisz go w innym miejscu."
                            if self.api:
                                self.api.close(force=True)
                            messagebox.showerror("Zapis projektu",f"{self.stage} {exc}",parent=self)
                            break
                        if self.api and result["task"]=="api_import":
                            report=result["session_report"]
                            try:
                                self.api.session.imported(result["source"],report)
                            except (OSError,ValueError) as exc:
                                messagebox.showwarning("Zapis historii",f"Dodano pomiary. Nie zapisano historii sesji. {exc}",parent=self.api.window)
                            self.api.close(force=True)
                            show_text(self,"Kontrola pobranych pomiarów",report_text(report))
                        self.start("check")
                        break
                    self.project["runs"].append(result)
                    if "evidence" in result:
                        self.project["reference_evidence"]=result["evidence"]
                    self.latest=result
                    self.present(result)
                    self.stage=describe(result).title
                    try:self.autosave()
                    except (OSError,ValueError):
                        self.stage="Nie zapisano wyniku. Zapisz projekt w innym folderze."
                        self.status.configure(text=self.stage)
                    break
            if self.job and not self._stopping:
                text=NAMES.get(self.job.request["task"],"Praca w toku")+f" · {int(time.monotonic()-self.started)} s"
                if self.status.cget("text")!=text:self.status.configure(text=text)
        self._poll_timer=self.after(10 if self.job and self._stopping else 100,self.poll)

    def present(self,result):
        task=result.get("task")
        info=describe(result)
        if hasattr(self,"project") and "fingerprint" in result and result["fingerprint"]!=fingerprint(self.project):
            return
        if task in GROUPS[2] and not fits(self.project,result,2,self.pair()):
            return
        if task in GROUPS[0]:
            self.measure_result=result
            self.check_table.delete(*self.check_table.get_children())
            self.set_check_note("")
            self.measure_summary.configure(text="")
        if task=="check":
            checks=result.get("checks",{})
            names={s["id"]:s["name"] for s in self.project["sources"]}
            self.check_table.delete(*self.check_table.get_children())
            self.check_messages={}
            self.checked_sources={str(i):row["source_id"] for i,row in enumerate(checks.get("sources",[]))}
            for i,r in enumerate(checks.get("sources",[])):
                state=source_state(r)
                self.check_table.insert("","end",iid=str(i),values=(names.get(r["source_id"],"Źródło"),"Odczytano" if r.get("spl") else "Brak",state))
                self.check_messages[str(i)]=state
            level=checks.get("levels",{})
            ok=level.get("status")=="VERIFIED"
            msg="Potwierdzono zmianę poziomu." if ok else "Sprawdź dane obu poziomów i przypisania pomiarów."
            if not ok:
                from rew_presentation import level_problem
                msg=level_problem(level.get("message"),msg)
            if level:
                self.check_table.insert("","end",iid="levels",values=("Zmiana poziomu subwooferów","Sprawdzono" if ok else "Sprawdź",msg))
                self.check_messages["levels"]=msg
            self.set_check_note("")
        elif task in ("standard","custom"):
            self.design_result=result
            self.design_summary.configure(text=info.reason if result.get("status")=="no_candidate" else "")
            for row in self.candidates.get_children():
                if row!="reference":
                    self.candidates.delete(row)
            curves=[]
            ref=result.get("reference_curve")
            if ref:
                curves.append(("Odniesienie",ref["frequency"],ref["spl"]))
            for c in result.get("candidates",[])[:2]:
                m=c["metrics"]
                self.candidates.insert("","end",iid=c["id"],values=(c["label"],"Symulacja do sprawdzenia" if c.get("safe") else "Niedopuszczony"))
                curves.append((c["label"],c["curve"]["frequency"],c["curve"]["spl"]))
            self.plot(self.design_plot,curves,"Suma stereo — symulacja w stanie pomiaru Dirac")
            self.export_button.pack_forget()
        elif task in {"compare","full_compare"}:
            self.compare_result=result
            if result.get("status")=="ok":
                labels={key:label for label,key in self.choices().items()}
                self.a_var.set(labels.get(result["config_a"],""))
                self.b_var.set(labels.get(result["config_b"],""))
                self.stage_var.set(result["stage"])
                note=next(reversed(notes(self.project,result)),None)
                self.choice.set(note["choice"] if note else "")
                self.matched.set(note["level_matched"] if note else False)
                self.note.set(note["note"] if note else "")
            self.compare_summary.configure(text="Wybierz wiersz, aby zobaczyć wykres." if result.get("rows") else "")
            if task=='full_compare':
                self.compare_summary.configure(text="Co zrobić teraz — "+info.reason)
                if self.full_window and self.full_window.winfo_exists():self.full_window.present(result)
            self.comparison.delete(*self.comparison.get_children())
            for i,r in enumerate(result.get("rows",[])):
                self.comparison.insert("","end",iid=str(i),values=(r["position"],ROLE_LABELS.get(r["role"],r["role"])))
            if result.get("rows"):
                self.comparison.selection_set("0")
                self.compare_curve()
            else:
                self.plot(self.compare_plot,[],"")
        elif task=="time_compare":
            self.time_result=result
            if self.time_window and self.time_window.winfo_exists():
                self.time_window.present(result)
            self.status.configure(text=info.title)
        elif task=="export" and result["status"]=="ok":
            messagebox.showinfo("Ustawienia do testu",result["message"]+"\n\n"+result["export_dir"],parent=self)
            folder(result["export_dir"])
            self.guide_dialog("trial")
        elif task=="export":
            messagebox.showwarning("Pliki do próby","Nie przygotowano plików. Sprawdź bieżący wariant i dane odniesienia.",parent=self)
        if hasattr(self,"layout_results"):
            self.dismiss_view()
            self.layout_results()
            self.refresh_guide()

    def select_candidate(self,event=None):
        self.export_button.pack_forget()
        ids=self.candidates.selection()
        if not ids or not self.design_result:
            self.candidate_note.configure(text="")
            self.candidate_note.grid_remove()
            return
        c=next((c for c in self.design_result.get("candidates",[]) if c["id"]==ids[0]),None)
        if c:
            s=c["settings"]
            self.candidate_note.configure(text=f"Opóźnienie subwoofera względem kolumny. Lewa strona {s['l_rel_ms']:.2f} ms, prawa {s['r_rel_ms']:.2f} ms. Wartości dla wyjść znajdziesz w plikach do próby.")
            self.candidate_note.grid()
            if c["safe"] and result_is_current(self.project,self.design_result) and not self.job:
                self.export_button.pack(side="left",padx=8)
        else:
            self.candidate_note.grid()
            self.candidate_note.configure(text="Obecny slot pozostaje odniesieniem. Aplikacja nie zmienia ustawień sprzętu.")

    def compare(self):
        choices=self.choices()
        if self.a_var.get() not in choices or self.b_var.get() not in choices:
            messagebox.showinfo("Porównanie","Dodaj konfiguracje w Mój system i przypisz do nich pomiary w Pomiary.",parent=self)
            return
        self.project["ui"]["compare_stage"]=self.stage_var.get()
        self.project["ui"].update(compare_a=choices[self.a_var.get()],compare_b=choices[self.b_var.get()])
        self.start("compare",{"stage":self.stage_var.get(),"a":choices[self.a_var.get()],"b":choices[self.b_var.get()]})

    def invalidate_comparison(self,event=None,persist=True):
        self.dismiss_view()
        if persist:
            a,b,stage=self.pair()
            self.project["ui"].update(compare_a=a,compare_b=b,compare_stage=stage)
            self.project["ui"].pop("full_comparison",None)
        self.note.set("")
        self.choice.set("")
        self.matched.set(False)
        self.compare_result=None
        self.time_result=None
        self.comparison.delete(*self.comparison.get_children())
        self.plot(self.compare_plot,[],"")
        self.compare_summary.configure(text="")
        self.layout_results()
        self.refresh_guide()

    def time_dialog(self):
        if self.job:
            return
        choices=self.choices()
        a,b=choices.get(self.a_var.get()),choices.get(self.b_var.get())
        if not a or not b or a==b:
            messagebox.showinfo("Czas i powtarzalność","Wybierz dwa różne ustawienia A i B nad tabelą. A będzie odniesieniem. Nazwy dodasz przyciskiem „Dodaj nazwę ustawienia”, a pomiary przypiszesz przez Pomiary → Opisz pomiary.",parent=self)
            return
        from rew_time_gui import TimeAnalysisWindow
        if self.time_window and self.time_window.winfo_exists():
            self.time_window.lift()
            return
        self.project["ui"].update(compare_stage=self.stage_var.get(),compare_a=a,compare_b=b)
        self.time_window=TimeAnalysisWindow(self,a,b,self.stage_var.get())

    def full_dialog(self):
        if self.job:return
        choices=self.choices();a=choices.get(self.a_var.get());b=choices.get(self.b_var.get())
        if not a or not b or a==b:
            messagebox.showinfo('Pełne porównanie','Wybierz dwa różne ustawienia A i B nad tabelą. A będzie odniesieniem.',parent=self);return
        if self.stage_var.get()!='Po Dirac':
            messagebox.showinfo('Pełne porównanie','Ta analiza dotyczy pomiarów po Dirac. Wybierz etap Po Dirac; zwykłe porównanie SPL pozostaje dostępne dla obu etapów.',parent=self);return
        from rew_comparison_gui import ComparisonWindow
        if self.full_window and self.full_window.winfo_exists():self.full_window.lift();return
        self.project['ui'].update(compare_stage='Po Dirac',compare_a=a,compare_b=b)
        self.full_window=ComparisonWindow(self,a,b)

    def compare_curve(self,event=None):
        ids=self.comparison.selection()
        if ids and self.compare_result and self.compare_result.get("curves"):
            c=self.compare_result["curves"][int(ids[0])]
            self.plot(self.compare_plot,[("A",c["frequency"],c["A"]),("B",c["frequency"],c["B"])],f"SPL · {c['role']} · {c['position']} · wspólne osie, bez wyrównania")

    def plot(self,frame,curves,title):
        for child in frame.winfo_children():
            child.destroy()
        if not curves:
            return
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        fig=Figure(figsize=(8,2.2),dpi=90,layout="constrained")
        ax=fig.add_subplot(111)
        for label,freq,spl in curves:
            ax.semilogx(freq,spl,label=label,linewidth=1.2)
        ax.set(xlabel="Częstotliwość [Hz]",ylabel="SPL [dB]",title=title)
        ax.grid(True,alpha=.25)
        ax.legend(fontsize=8)
        canvas=FigureCanvasTkAgg(fig,master=frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both",expand=True)

    def export(self):
        ids=self.candidates.selection()
        if ids and self.design_result and self.shown_result() is self.design_result and result_is_current(self.project,self.design_result) and any(c["id"]==ids[0] and c["safe"] for c in self.design_result["candidates"]):
            self.start("export",{"result":self.design_result,"candidate_id":ids[0]})

    def listening(self):
        r=self.compare_result
        if self.job or not r or self.shown_result() is not r or r["status"]!="ok" or not result_is_current(self.project,r):
            messagebox.showinfo("Odsłuch","Najpierw porównaj te ustawienia.",parent=self)
            return
        if not self.choice.get():
            messagebox.showinfo("Odsłuch","Wskaż A, B lub brak wyraźnej różnicy.",parent=self)
            return
        self.project["listening"].append({"a":r["config_a"],"b":r["config_b"],"stage":r["stage"],"choice":self.choice.get(),"level_matched":self.matched.get(),"note":self.note.get().strip(),"author":"użytkownik","created":utc_now(),"run_id":r["run_id"]})
        try:
            self.autosave()
        except (ValueError,OSError):
            self.project["listening"].pop()
            messagebox.showerror("Odsłuch","Nie zapisano wyboru. Sprawdź folder projektu.",parent=self)
            return
        self.refresh_guide()

    def shown_result(self):
        page=self.tabs.index(self.tabs.select())
        r=(self.measure_result,self.design_result,self.compare_result)[page]
        if page==2 and self.full_window and r and r.get("full_request")!=self.full_window.request():
            return None
        if fits(self.project,r,page,self.pair()):
            return r
        return None

    def selection_text(self):
        page=self.tabs.index(self.tabs.select())
        tree=(self.check_table,self.candidates,self.comparison)[page]
        if tree.selection():
            return "Wybrano — "+" · ".join(map(str,tree.item(tree.selection()[0],"values")))
        return ""

    def summary(self):
        from rew_user_report import write_summary
        r=self.shown_result()
        if not r or self.job:
            messagebox.showinfo("Podsumowanie","Brak bieżącego wyniku w tej zakładce.",parent=self)
            return
        selection=self.selection_text()
        path=filedialog.asksaveasfilename(parent=self,initialfile="REWDO_"+NAMES[r["task"]].replace(" ","_")+".md",defaultextension=".md",filetypes=[("Raport","*.md")])
        if path:
            if self.job or self.shown_result() is not r or selection!=self.selection_text():
                self.status.configure(text="Zmieniono wybór. Nie zapisano raportu.")
                return
            try:
                target=io_path(path)
                protected=[self.path]+[s.get("path") for s in self.project["sources"]]
                if target.suffix.lower()!=".md" or any(p and target.resolve()==io_path(p).resolve() for p in protected):
                    raise ValueError("Wybierz osobny plik Markdown.")
                write_summary(target,self.project,r,selection=selection)
            except (ValueError,OSError):
                messagebox.showerror("Podsumowanie","Nie zapisano raportu. Wybierz inny folder lub nazwę.",parent=self)
                return
            self.status.configure(text="Zapisano podsumowanie.")

    def dismiss_view(self):
        if self.viewer is not None:
            win,self.viewer=self.viewer,None
            if win.winfo_exists():win.destroy()

    def explain(self):
        self.view_result(False)

    def details(self):
        self.view_result(True)

    def view_result(self,technical):
        self.dismiss_view()
        r=self.shown_result()
        title="Diagnostyka" if technical else "Szczegóły"
        parent=self.focus_get()
        win=self.viewer=self.dialog(title,"790x480")
        def close(event=None):
            self.dismiss_view()
            if parent and parent.winfo_exists():parent.focus_set()
        win.bind("<Escape>",close)
        win.protocol("WM_DELETE_WINDOW",close)
        ttk.Label(win,text=title+"  /  "+(NAMES[r["task"]] if r else STEPS[self.tabs.index(self.tabs.select())]),style="Heading.TLabel").pack(anchor="w",padx=18,pady=14)
        foot=ttk.Frame(win,padding=12)
        foot.pack(side="bottom",fill="x")
        ttk.Button(foot,text="Wróć",command=close).pack(side="right")
        box=ttk.Frame(win,padding=(16,0))
        box.pack(fill="both",expand=True)
        text=tk.Text(box,wrap="word",font=("Consolas" if technical else self.font_family,10),relief="flat",padx=6,pady=6)
        scroll=ttk.Scrollbar(box,command=text.yview)
        scroll.pack(side="right",fill="y")
        text.configure(yscrollcommand=scroll.set)
        text.pack(fill="both",expand=True)
        content="Brak bieżącego wyniku w tej zakładce. "+self.guide_reason.cget("text")
        if r:
            content=self.selection_text()+"\n\n"+(diagnostic(self.project,r) if technical else ordinary(self.project,r,True))
        text.insert("end",content.strip())
        text.configure(state="disabled")
        text.focus_set()
        ttk.Button(foot,text="Kopiuj",command=lambda:(self.clipboard_clear(),self.clipboard_append(text.get("1.0","end-1c")))).pack(side="left",padx=5)
        if technical and r and r.get("directory") and io_path(r["directory"]).is_dir():
            ttk.Button(foot,text="Otwórz folder techniczny",command=lambda:folder(r["directory"])).pack(side="left",padx=5)

    def cancel(self):
        if self.job and not self._stopping:
            self._stopping=True
            self.stage="Przerywanie…" if self.job.cancel() else "Kończenie zadania…"
            self.stop.configure(state="disabled")
            self.status.configure(text=self.stage)
            self.after_cancel(self._poll_timer)
            self._poll_timer=self.after(5,self.poll)

    def destroy(self):
        if getattr(self,'_rewdo_destroying',False):return
        self._rewdo_destroying=True
        if self.plan_dialog:self.plan_dialog.close(force=True)
        if getattr(self,"_poll_timer",None):self.after_cancel(self._poll_timer)
        if self.api:
            self.api.close(force=True)
        for name in ('full_window','time_window'):
            window=getattr(self,name,None)
            if window is not None and window.winfo_exists():window.close()
        super().destroy()
        for key,value in list(self.__dict__.items()):
            if isinstance(value,tk.Variable):setattr(self,key,None)

    def close(self):
        if self.plan_dialog:
            self.plan_dialog.close()
            return
        if self.job:
            if messagebox.askyesno("Zamknij","Przerwać obliczenia i zamknąć po zatrzymaniu procesów?",parent=self):
                self.cancel()
                def finish():
                    if self.job:
                        self.after(30,finish)
                    else:
                        self.autosave()
                        self.destroy()
                self.after(30,finish)
            return
        self.autosave()
        self.destroy()


def main():
    App().mainloop()
    return 0


if __name__=="__main__":
    raise SystemExit(main())
