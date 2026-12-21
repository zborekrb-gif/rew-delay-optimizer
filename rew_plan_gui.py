"""Asystent kontroli MLP i 3POS. Jedna sesja odczytu, bez poleceń REW."""

from __future__ import annotations
from copy import deepcopy
import json
from pathlib import Path
from rew_paths import io_path
from queue import Queue, Empty
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

from rew_api_client import DEFAULT_REW_API_URL, normalise_api_url, REWApiError
from rew_monitor_gui import show_text, confirm_raw
from rew_project import digest, put_measurement_preset, changed, atomic_json
from rew_session_monitor import Session
import rew_session_plan as plan
import rew_plan_profiles as profiles
from rew_guidance import ROLE_LABELS

GOALS={profiles.CONTROL:"Sprawdź lewą i prawą stronę oraz obie razem",
       profiles.RAW:"Przygotuj pomiary bazowe",profiles.AB:"Porównaj A i B po Dirac",
       profiles.TIME:"Porównaj czas dla A i B"}
import rew_plan_store as db


class PlanDialog:
    def __init__(self, host):
        self.host = host
        self.check_project = False
        self.ready_code = None
        self.project_id = host.project["id"]
        self.reader = host.session_reader
        self.reader.cancel()
        self.window = host.dialog("Plan sesji", "1040x725")
        w = self.window
        self.store = self.p = self.job = self.session = None
        self.fresh = self.running = self.closed = self.pending = False
        self.interval = 2
        self.rows = []
        self.items = {}
        self.queue = Queue()
        self.view = "setup"
        self.timer = None
        self.footer = ttk.Frame(w, padding=(10, 6))
        self.footer.pack(fill="x", side="bottom")
        self.msg = tk.StringVar(w)
        self.notice = ttk.Label(self.footer, textvariable=self.msg, foreground="#1c5269")
        self.notice.pack(side="left", fill="x", expand=True)
        self.cancel = ttk.Button(self.footer, text="Anuluj odczyt", command=self.stop_job)
        ttk.Button(self.footer, text="Zamknij", command=self.close).pack(side="right")
        self.canvas = tk.Canvas(w, highlightthickness=0, background=host.paper, takefocus=False)
        scroll = ttk.Scrollbar(w, orient="vertical", command=self.canvas.yview)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.body = ttk.Frame(self.canvas, padding=(15, 10))
        self.slot = self.canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self.resize)
        w.bind("<FocusIn>", self.reveal)
        w.bind("<MouseWheel>", self.wheel)
        w.protocol("WM_DELETE_WINDOW", self.close)
        w.bind("<Escape>",lambda event:self.close())
        self.setup()
        self.tick()

    def resize(self, e):
        self.canvas.itemconfigure(self.slot, width=e.width)
        self.notice.configure(wraplength=max(200, e.width - int(290 * self.host.ui_scale)))
        if self.view == "plan":
            self.card.configure(wraplength=max(240, e.width - 90))
            self.where.configure(wraplength=max(240,e.width-90))
            self.progress.configure(wraplength=max(240, e.width - 70))

    def wheel(self, e):
        if not isinstance(e.widget, ttk.Treeview):
            self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")

    def reveal(self, e):
        if not str(e.widget).startswith(str(self.body)) or not e.widget.winfo_ismapped():
            return
        y = e.widget.winfo_rooty() - self.canvas.winfo_rooty()
        h = self.canvas.winfo_height()
        if y < 0 or y + e.widget.winfo_height() > h:
            self.canvas.yview_moveto(
                max(
                    0,
                    (e.widget.winfo_rooty() - self.body.winfo_rooty() - h / 3)
                    / max(1, self.body.winfo_height()),
                )
            )

    def invoke(self, action):
        if self.job or self.closed:
            return
        try:
            action()
        except Exception as exc:
            self.error(exc)

    def error(self, exc):
        self.msg.set(str(exc)[:280])
        messagebox.showerror("Plan sesji", str(exc), parent=self.window)

    def ask(self, text):
        return messagebox.askyesno("Plan sesji", text, parent=self.window, default="no")

    def button(self, parent, text, action, side="left"):
        b = ttk.Button(parent, text=text, command=lambda: self.invoke(action))
        b.pack(side=side, padx=(0, 5), pady=2)
        return b

    def bar(self):
        b = ttk.Frame(self.body)
        b.pack(fill="x", pady=3)
        return b

    def reset(self):
        for x in self.body.winfo_children():
            x.destroy()
        self.canvas.yview_moveto(0)

    def setup(self):
        from REWDO_GUI import field

        self.view = "setup"
        self.reset()
        self.msg.set("Plan działa lokalnie. Pomiary uruchamiasz wyłącznie w REW.")
        self.paths = db.discover(self.project_id)
        if self.paths:
            ttk.Label(self.body, text="Wznów zapisany plan", font=(self.host.font_family, 13, "bold")).pack(
                anchor="w"
            )
            labels = []
            for path in self.paths:
                try:
                    p = json.loads(path.read_text("utf-8"))["data"]
                    labels.append(
                        f"{p['updated'][:19]} UTC · {profiles.title(p)} · {p['state']} · {p['plan_id'][:7]}"
                    )
                except Exception:
                    labels.append("Sprawdź plik · " + path.parent.name[:7])
            b = self.bar()
            self.previous = ttk.Combobox(b, state="readonly", values=labels, width=48)
            self.previous.current(0)
            self.previous.pack(side="left", fill="x", expand=True, padx=(0, 8))
            self.button(b, "Otwórz plan", self.resume)
            ttk.Separator(self.body).pack(fill="x", pady=10)
        ttk.Label(self.body, text="Nowy plan sesji", font=(self.host.font_family, 14, "bold")).pack(
            anchor="w"
        )
        form = self.bar()
        form.columnconfigure(1, weight=1)
        self.choices = {"": "", **self.host.choices()}
        self.mode = tk.StringVar(self.window,profiles.CONTROL)
        self.goal = field(form, 0, "Cel", GOALS[profiles.CONTROL], GOALS.values())
        def sync_goal(*args):
            goal=next((key for key,title in GOALS.items() if title==self.goal.get()),None)
            if not goal:return
            if self.mode.get()!=goal:self.mode.set(goal)
        self.goal.trace_add("write",sync_goal)
        self.template = tk.StringVar(self.window,"MLP")
        ttk.Label(form,text="Miejsca mikrofonu").grid(row=1,column=0,sticky="w",padx=5,pady=4)
        number=ttk.Combobox(form,values=("Główne miejsce odsłuchu","Trzy miejsca mikrofonu"),state="readonly")
        number.grid(row=1,column=1,sticky="ew",padx=5,pady=4)
        number.current(0)
        number.bind("<<ComboboxSelected>>",lambda e:self.template.set(("MLP","3POS")[number.current()]))
        self.template.trace_add("write",lambda *args:number.current(int(self.template.get()=="3POS")))
        self.config = field(form, 2, "Ustawienie / A", "", self.choices or [""])
        self.add = field(form, 3, "Lub nowa nazwa A")
        self.key_b = field(form, 4, "Ustawienie B", "", self.choices)
        self.add_b = field(form, 5, "Lub nowa nazwa B")
        self.n = field(form, 6, "Pomiary kolumny z subwooferem na stronę", "3", ["2", "3"])
        self.stereo = field(form, 7, "Trzy dodatkowe pomiary obu stron razem", "Nie", ["Nie", "Tak"])
        self.bridge = field(form, 8, "Kontrola zmiany poziomu", "Nie", ["Nie", "Tak"])
        self.design=tk.StringVar(self.window,"P1")
        self.design_view=field(form,9,"Miejsce do projektowania","Miejsce 1",
                               ["Miejsce 1","Miejsce 2","Miejsce 3"])
        def choose_design(*args):
            value="P"+self.design_view.get()[-1:]
            if self.design.get()!=value:self.design.set(value)
        self.design_view.trace_add("write",choose_design)
        self.design.trace_add("write",lambda *_:self.design_view.set("Miejsce "+self.design.get()[1:]))
        self.stage = field(form, 10, "Etap", "", ["Przed Dirac", "Po Dirac"])
        self.places = [
            field(form, 11 + i, label, "MLP" if not i else "")
            for i, label in enumerate(
                ["Główne miejsce odsłuchu", "Po lewej od miejsca odsłuchu", "Po prawej od miejsca odsłuchu"]
            )
        ]
        self.system = field(form, 14, "Wymagany stan toru")
        self.level = field(form, 15, "Poziom / ustawienie głośności")
        self.timing = field(form, 16, "Odniesienie czasu w REW")
        self.hint = ttk.Label(self.body, wraplength=620)
        self.hint.pack(anchor="w", pady=5)

        controls = {row: form.grid_slaves(row=row) for row in range(2, 14)}

        def update(*_):
            three = self.template.get() == "3POS"
            mode = self.mode.get()
            self.goal.set(GOALS.get(mode,mode))
            is_raw = mode == profiles.RAW
            hidden = {2, 3, 4, 5, 10} if is_raw else {6, 7, 8, 9}
            if mode == profiles.CONTROL:
                hidden.update((4, 5))
            if mode==profiles.AB:hidden.add(10)
            if not three:
                hidden.update((9, 12, 13))
            for row, widgets in controls.items():
                for widget in widgets:
                    if row in hidden:
                        widget.grid_remove()
                    else:
                        widget.grid(row=row-9 if row>=11 else row+3)
            if is_raw:
                count = (4 + 2 * (2 if self.n.get() == "2" else 3) + 3 * (self.stereo.get() == "Tak")) * (
                    3 if three else 1
                ) + 2 * (self.bridge.get() == "Tak")
                note = "Do doboru zwrotnicy służy jedno miejsce. Sprawdź poziomy subwooferów w „Moim systemie”. Drugi poziom zapisz w osobnym pliku."
            else:
                count = {profiles.CONTROL: 3, profiles.AB: 6, profiles.TIME: 12}.get(mode, 0) * (
                    3 if three else 1
                )
                note = (
                    "L, R i L+R. Wpisz wymagane warunki. Program nie odczytuje ustawień SHD."
                    if mode == profiles.CONTROL
                    else "A oraz B muszą być w jednym pliku dla danego miejsca. "
                    + (
                        "Potrzebna jest jedna migawka REW z impulsami. Trzy serie dla A i jedna dla B."
                        if mode == profiles.TIME
                        else "Etap Po Dirac · A i B po jednej serii."
                    )
                )
            self.hint.configure(text=f"Liczba zapisów: {count}. " + note)

        for v in (self.template, self.mode, self.n, self.stereo, self.bridge):
            v.trace_add("write", update)
        update()
        bar = self.bar()
        self.button(bar, "Utwórz plan", self.create).configure(style="PlanMain.TButton")
        self.button(bar, "Zapisz szkic", lambda: self.draft(True))
        self.button(bar, "Wczytaj szkic", lambda: self.draft(False))

    def draft(self, save):
        path = db.root(self.project_id) / ("szkic_" + digest(str(self.host.path))[:12] + ".json")
        fields = [
            self.template,
            self.config,
            self.add,
            self.stage,
            *self.places,
            self.system,
            self.level,
            self.timing,
            self.mode,
            self.key_b,
            self.add_b,
            self.n,
            self.stereo,
            self.bridge,
            self.design,
        ]
        if save:
            atomic_json(path, dict(schema=1, values=[v.get() for v in fields]))
            self.msg.set("Szkic zapisany. Aby wrócić, wybierz „Wczytaj szkic”.")
        else:
            d = json.loads(path.read_text("utf-8"))
            if d["schema"] != 1 or len(d["values"]) != len(fields):
                raise ValueError("Nieobsługiwany szkic.")
            for var, value in zip(fields, d["values"]):
                var.set(value)

    def create(self):
        host = self.host
        project = deepcopy(host.project)
        mode = self.mode.get()
        raw = mode == profiles.RAW
        ab = mode in (profiles.AB, profiles.TIME)
        key = self.choices.get(self.config.get()) if not raw else ""
        label = self.add.get().strip() if not raw else ""
        key_b = self.choices.get(self.key_b.get()) if ab else ""
        label_b = self.add_b.get().strip() if ab else ""
        if label_b and key_b:
            raise ValueError("Dla B wybierz istniejące ustawienie albo dodaj nowe.")
        if label_b and label_b.casefold() == label.casefold():
            raise ValueError("Wpisz dwie odróżnialne nazwy A i B.")
        if ab and label_b:
            key_b = put_measurement_preset(project, label_b)["key"]
        if label and key:
            raise ValueError("Wybierz istniejące ustawienie albo dodaj nowe. Wyczyść jedno z pól.")
        if label:
            key = put_measurement_preset(project, label)["key"]
        if not key and not raw:
            raise ValueError("Wskaż ustawienie lub wpisz jego nazwę.")
        if self.template.get() not in ("MLP", "3POS"):
            raise ValueError("Wskaż MLP albo 3POS.")
        places = [x.get() for x in self.places[: 1 if self.template.get() == "MLP" else 3]]
        if not host.path:
            host.autosave()
        p = plan.new_plan(
            project,
            host.path,
            key,
            "Po Dirac" if mode==profiles.AB else self.stage.get(),
            places,
            self.level.get(),
            self.timing.get(),
            self.system.get(),
            mode=mode,
            key_b=key_b,
            n=int(self.n.get()) if raw else 3,
            stereo=raw and self.stereo.get() == "Tak",
            bridge=raw and self.bridge.get() == "Tak",
            design=self.design.get() if raw and len(places) == 3 else "P1",
        )
        if label or label_b:
            label = " · ".join(x for x in (label, label_b) if x)
            if not self.ask(
                "Dodać ustawienie „"
                + label
                + "” do projektu? Zmiana konfiguracji unieważni zależne wyniki."
            ):
                return
            self.update_project(project)
        store = db.Store(self.project_id, p["plan_id"])
        try:
            store.save(p)
        except Exception:
            store.close()
            raise
        self.store, self.p = store, p
        self.dashboard()

    def resume(self):
        path = self.paths[self.previous.current()]
        store = db.Store(self.project_id, path.parent.name)
        try:
            legacy = path != store.path
            if legacy:
                p = store.decode(path)
                release=path.parents[3].name.split("_")[-1]
                if p["operation"] or store.path.exists():
                    raise ValueError(f"Dokończ zapis planu w {release} lub otwórz bieżącą kopię.")
                if not self.ask(
                    f"Utworzyć kopię planu z {release}? Zachowaj pliki źródłowe. Niezapisane wskazania z REW trzeba wybrać ponownie."
                ):
                    store.close()
                    return
                for step in p["steps"].values():
                    if (step["pick"] or {}).get("kind") == "REW":
                        step["pick"] = None
                plan.event(p, f"Skopiowano plan z {release}")
            try:
                if not legacy:
                    p = store.load()
            except ValueError:
                if not self.ask(
                    "Nie można odtworzyć planu. Zachować uszkodzony plik i sprawdzić poprzednią kopię?"
                ):
                    store.close()
                    return
                p = store.restore()
            if io_path(p["project_path"]).resolve() != self.host.path.resolve():
                if not self.ask(
                    "Czy projekt przeniesiono? Tak wiąże plan z nową ścieżką. Dla kopii wybierz Nie i utwórz nowy plan."
                ):
                    store.close()
                    return
                p["project_path"] = str(self.host.path.resolve())
                plan.event(p, "Przeniesiono projekt")
            db.checked_config(p, self.host.project)
            if p["state"] == plan.ACTIVE:
                p["state"] = plan.PAUSED
            if legacy:
                store.save(p)
        except Exception:
            store.close()
            raise
        self.store, self.p = store, p
        self.dashboard()
        self.verify()

    def dashboard(self):
        from REWDO_GUI import table

        self.reset()
        self.view = "plan"
        self.msg.set("Wskazanie pomiaru wymaga osobnego zapisu.")
        self.progress = ttk.Label(
            self.body, font=(self.host.font_family, 13, "bold"), wraplength=720
        )
        self.progress.pack(anchor="w")
        edge = tk.Frame(self.body, background=self.host.edge)
        edge.pack(fill="x", pady=(5, 6))
        self.where=ttk.Label(edge,padding=(12,8,12,1),style="GuideTitle.TLabel",wraplength=750)
        self.where.pack(fill="x",padx=(2,0))
        self.card = ttk.Label(edge, padding=(12,3,12,9), style="Guide.TLabel", wraplength=750)
        self.card.pack(fill="x", padx=(2,0))
        self.matrix = ttk.Frame(self.body)
        self.matrix.pack(fill="x")
        self.cells = {}
        self.queue_view = None
        if profiles.extended(self.p):
            self.queue_view = table(
                self.matrix,
                [
                    ("mic", "Miejsce", 105),
                    ("block", "Blok", 138),
                    ("role", "Co grało", 225),
                    ("rep", "Zapisy", 94),
                    ("status", "Stan", 145),
                    ("filename", "Przebieg", 300),
                ],
                4,
            )
            self.queue_view.column("role",minwidth=int(215*self.host.ui_scale))
            self.queue_view.pack(fill="x")
            if not self.host.contrast:self.queue_view.tag_configure("saved",background="#edf7f3",foreground="#22674f")
            self.queue_view.tag_configure("check", background="#fff1d2")
            self.queue_view.tag_configure("picked", background="#dae8f7")

            def jump(e):
                tree = self.queue_view
                code = tree.identify_row(e.y) if e.keysym != "Return" else tree.focus()
                if code:
                    self.invoke(lambda: self.select(code))

            self.queue_view.bind("<ButtonRelease-1>", jump)
            self.queue_view.bind("<Return>", jump)
        if not self.queue_view:
            self.matrix.columnconfigure(0,weight=1,uniform="channel")
            for j,title in enumerate(("Mikrofon","Lewa","Prawa","Obie razem")):
                self.matrix.columnconfigure(j,weight=1,uniform="channel")
                ttk.Label(self.matrix,text=title,anchor="center" if j else "w",
                          style="PlanHead.TLabel",padding=(6,4)).grid(row=0,column=j,sticky="ew",padx=1)
            for i,mic in enumerate(self.p["places"],1):
                ttk.Label(self.matrix,text=mic,wraplength=int(162*self.host.ui_scale),padding=(6,2)).grid(
                    row=i,column=0,sticky="ew")
                for j,ch in enumerate(plan.ROLES,1):
                    code=f"P{i}/{ch}"
                    self.cells[code]=button=ttk.Button(self.matrix,width=8,
                        command=lambda k=code:self.invoke(lambda:self.select(k)))
                    button.grid(row=i,column=j,sticky="nsew",padx=2,pady=1)
                    button.bind("<FocusIn>",lambda e,k=code:self.cell_description(k))
                    button.bind("<FocusOut>",lambda e:self.cell_description())
            self.legend=ttk.Label(self.matrix,style="PlanLegend.TLabel",padding=(6,4),wraplength=690)
            self.legend.grid(row=len(self.p["places"])+1,column=0,columnspan=4,sticky="ew")
            self.cell_description()
        top = self.tools = self.bar()
        def menu(title,actions):
            button=ttk.Menubutton(top,text=title)
            popup=tk.Menu(button,tearoff=False)
            for name,fn in actions:
                popup.add_command(label=name,command=lambda action=fn:self.invoke(action))
            button.configure(menu=popup)
            button.pack(side="left",padx=(0,5))
        self.url = tk.StringVar(self.window, DEFAULT_REW_API_URL)
        self.address = ttk.Entry(self.body, textvariable=self.url, width=23)
        self.url.trace_add("write", self.address_changed)
        def address():
            value=simpledialog.askstring("Połączenie z REW","Adres lokalny REW",initialvalue=self.url.get(),parent=self.window)
            if value and value!=self.url.get():
                normalise_api_url(value)
                self.url.set(value)
        menu("Źródło",[("Wybierz plik…",self.choose_file),("Połącz z REW",self.connect),
                       ("Adres połączenia…",address),("Zatrzymaj",self.disconnect)])
        menu("Sesja",[("Pauza lub wznowienie",self.pause),("Wróć do braku",self.next_missing),
                      ("Odłóż krok",self.defer),("Korekta…",self.correct),("Zakończ",self.finish)])
        menu("Plan i pliki",[("Podsumowanie",lambda:show_text(self.window,"Plan sesji",plan.report(self.p))),
                             ("Zapisz raport",lambda:self.verify("report")),("Folder planu",self.folder),
                             ("Sprawdź pliki",self.verify),("Wskaż przeniesiony plik…",self.locate)])
        self.stop_read=self.button(top,"Zatrzymaj",self.disconnect,"right")
        self.stop_read.pack_forget()
        self.ready_button=self.button(top,"Potwierdź gotowość…",self.ready,"right")
        self.list_button=self.button(top,"Cały plan",lambda:self.list_view(not self.candidates_visible))
        self.origin_label=ttk.Label(self.body,text="W menu Źródło wybierz plik lub połącz się z REW.",wraplength=730)
        self.origin_label.pack(fill="x",pady=4)
        self.target=ttk.Label(self.body,wraplength=740)
        self.table = table(
            self.body,
            [
                ("title", "Przebieg", 330),
                ("hint", "Rozpoznano", 220),
                ("state", "Stan / źródło", 195),
                ("date", "Data w REW", 180),
            ],
            4,
        )
        self.table.column("hint",minwidth=int(215*self.host.ui_scale))
        self.choice_bar = b = ttk.Frame(self.body)
        self.assign_button = self.button(b, "Przypisz…", self.pick)
        self.button(b, "Cofnij wskazanie", lambda: self.change(plan.clear, self.p["current"]))
        self.button(b,"Pomiń wpis",self.ignore)
        if profiles.extended(self.p):
            self.button(b, "Pobierz całą grupę z REW…", lambda: self.capture(together=True),"right")
        b=self.actions=self.bar()
        self.pause_button = self.button(b,"Pauza",self.pause)
        self.transfer_button = self.button(b,"Przejrzyj przypisania",self.transfer)
        self.save_button = self.button(b,"Zapisz grupę" if self.queue_view else "Zapisz pozycję",self.capture,"right")
        if profiles.raw(self.p):
            self.button(b,"Zapisz tylko do sprawdzenia",lambda:self.capture(diagnostic=True),"right")
        self.ignored = set()
        self.list_view(False)
        self.render()

    def list_view(self,candidates):
        self.candidates_visible=bool(candidates and self.items)
        self.list_button.configure(text=("Cały plan" if self.queue_view else "Ukryj listę") if self.candidates_visible else "Wybierz pomiar",
                                   state="normal" if self.items else "disabled")
        if self.items and not self.list_button.winfo_manager():self.list_button.pack(side="left",padx=3)
        if not self.items:self.list_button.pack_forget()
        if self.candidates_visible:
            if self.queue_view:self.matrix.pack_forget()
            self.target.pack(fill="x",before=self.actions)
            self.table.pack(fill="x",before=self.actions,pady=(3,1))
            self.choice_bar.pack(fill="x",before=self.actions)
        else:
            for w in (self.table.container,self.target,self.choice_bar):w.pack_forget()
            if self.queue_view:self.matrix.pack(fill="x",before=self.tools)
        self.primary_action()

    def folder(self):
        from REWDO_GUI import folder

        folder(self.store.folder)

    def describe_step(self, step):
        p = self.p
        key = step.get("preset", p["key"])
        label = self.host.config_label(key) if key else "Pomiary bazowe"
        if step.get("block") == "GAIN":
            label = "Drugi poziom · zmienia się tylko SUB"
        if step.get("block") in ("RAW", "GAIN"):
            try:
                gain = profiles.level_for(
                    self.host.project, "raw" if step["block"] == "RAW" else "listening"
                )
                level = f" · subwoofery {gain:g} dB według projektu"
            except ValueError:
                level = " · sprawdź poziom subwooferów w „Moim systemie”"
        else:
            level = ""
        if step.get("block") == "RAW":
            return "Bez Dirac, zwrotnicy i korekcji · 0 ms · normalna polaryzacja · REL 120 Hz"+level
        return f"{label} · {step.get('stage', p['stage'])}{level}"

    def cell_description(self,code=None):
        text="✓ Zapisano   ·   Kolumny oznaczają mierzoną stronę systemu."
        if code:
            step=self.p["steps"][code]
            side={"L":"lewa strona","R":"prawa strona","L+R":"obie strony razem"}[step["channel"]]
            text=f'{step["microphone"]} · {side} · {plan.status(step)}'
        self.legend.configure(text=text)

    def draw_queue(self):
        tree = self.queue_view
        p = self.p
        for code, s in p["steps"].items():
            b = s["pick"] or s["proof"] or {}
            tag = (
                "check"
                if s["issue"] or s["deferred"]
                else "picked"
                if s["pick"]
                else "saved"
                if plan.saved(s)
                else ""
            )
            row = (
                s["microphone"],
                {"GAIN":"Drugi poziom","RAW":"Bazowe"}.get(s["block"],s["block"]),
                ROLE_LABELS.get(s["role"],s["role"]),
                f"{s['repeat']}/{s['total']}",
                "✓ Zapisano" if tag=="saved" else plan.status(s),
                b.get("title", ""),
            )
            if tree.exists(code):
                tree.item(code, values=row, tags=(tag,))
            else:
                tree.insert("", "end", iid=code, values=row, tags=(tag,))
        tree.selection_set(p["current"])
        tree.focus(p["current"])
        tree.see(p["current"])

    def ready(self):
        p = self.p
        if p["state"] != plan.ACTIVE:
            raise ValueError("Wznów plan przed potwierdzeniem.")
        code = p["current"]
        step = p["steps"][code]
        if self.ask(
            f"{code} · {step['microphone']} · {step['role']}\n{self.describe_step(step)}\n{p['system']} · {p['level']} · {p['timing']}\n\nPotwierdzasz położenie mikrofonu, tor, kanał i gotowość? Program nie uruchamia sygnału."
        ):
            self.ready_code = code
            self.change(plan.event, "Potwierdzono gotowość", code)
            self.msg.set("Gotowość potwierdzona. Pomiar pozostaje pod Twoją kontrolą w REW.")

    def primary_action(self):
        p=self.p
        n,total,k=plan.counts(p)
        pending = any(x["pick"] for x in plan.group(p, p["current"]))
        primary = (
            self.pause_button
            if p["state"] == plan.PAUSED
            else self.save_button
            if pending
            else self.transfer_button
            if n == total and not k
            else self.assign_button if self.candidates_visible else self.ready_button if not self.ready_code else None
        )
        for b in (self.save_button, self.assign_button, self.transfer_button, self.pause_button, self.ready_button):
            b.configure(style="PlanMain.TButton" if b == primary else "TButton")

    def render(self):
        p = self.p
        if p["current"] != self.ready_code or p["state"] != plan.ACTIVE:
            self.ready_code = None
        self.ready_button.configure(
            text="Gotowość potwierdzona" if self.ready_code else "Potwierdź gotowość…"
        )
        n, total, k = plan.counts(p)
        self.primary_action()
        width = self.canvas.winfo_width()
        if width > 300:
            self.card.configure(wraplength=width - 90)
            self.where.configure(wraplength=width - 90)
            self.progress.configure(wraplength=width - 70)
        goal=GOALS[p.get("mode",profiles.CONTROL)]
        self.progress.configure(text=f"{goal} · {p['state']}   ·   Zapisano {n} z {total}"+(f"   ·   Czeka na zapis {k}" if k else ""))
        self.pause_button.configure(text="Pauza" if p["state"] == plan.ACTIVE else "Wznów")
        if self.queue_view:
            self.draw_queue()
        if self.cells:self.cell_description()
        for code in self.cells:
            s = p["steps"][code]
            style = (
                "PlanNow"
                if s["issue"] or code == p["current"] and not s["pick"] and not plan.saved(s)
                else "PlanWait"
                if s["pick"]
                else "PlanSaved"
                if plan.saved(s)
                else ""
            )
            status=plan.status(s)
            if style=="PlanSaved":
                text="✓" if not self.host.contrast else "✓ Zapisano"
            elif style=="PlanNow" and not s["issue"]:
                text="Brak"
            else:
                text=status
            self.cells[code].configure(style=style+".TButton" if style else "TButton",text=text)
            if self.cells[code]==self.window.focus_get():self.cell_description(code)
        s = p["steps"][p["current"]]
        side = {"L": "Lewa strona", "R": "Prawa strona", "L+R": "Obie strony razem"}[s["channel"]]
        note = s["issue"] or (
            "Wskazano " + s["pick"]["title"] + " · przed zmianą miejsca zapisz dane."
            if s["pick"]
            else "Zapisano " + s["proof"]["title"]
            if s["proof"]
            else "Wybierz rzeczywisty przebieg. Pomiar uruchamiasz w REW."
        )
        if p["state"] == plan.PAUSED:
            note = "Wybierz „Wznów”. Przed dalszą pracą sprawdź pozycję i tor."
        if p["state"] in (plan.PARTIAL, plan.FINISHED):
            note = (
                "Sprawdź podsumowanie przed przekazaniem zapisanych źródeł."
                if p["state"] == plan.FINISHED
                else "Zakończono z brakami. Wybierz „Wznów”, aby je uzupełnić."
            )
        elements = {"main": "tylko C1", "sub": "tylko REL"}.get(s["role"].split()[-1], "C1 i REL")
        if s.get("block") == "B" and not s["pick"] and not s["proof"] and p["state"] == plan.ACTIVE:
            note = "Ustawienie B. Zachowaj A w REW. Zapisz obie serie razem bez zmiany miejsca mikrofonu."
        if s.get("block") == "GAIN" and not s["pick"] and not s["proof"]:
            note = "Sprawdź pozycję i drugi poziom SUB. Zachowaj ten sam tor, mikrofon i głośność główną."
        if s["pick"] and p["state"]==plan.ACTIVE:
            note = "Wskazano " + s["pick"]["title"] + " · dane czekają na zapis."
        repeat=f" · pomiar {s['repeat']} z {s['total']}" if s["total"]>1 else ""
        missing=not s["pick"] and not s["proof"] and p["state"]==plan.ACTIVE
        heading="Brakuje pomiaru — "+side.lower() if missing else side
        here=[x for x in p["steps"].values() if x["mic_id"]==s["mic_id"]]
        place=f'Miejsce {s["mic_id"][1:]} z {len(p["places"])} · {s["microphone"]} · zapisano {sum(bool(plan.saved(x)) for x in here)} z {len(here)}'
        self.target.configure(text=f'Wybierz pomiar · {s["microphone"]} · {ROLE_LABELS.get(s["role"],side)}{repeat}')
        if n==total and not k and not self.queue_view:
            place=f"Komplet pomiarów · {place}"
            note="Przejrzyj przypisania przed przekazaniem pomiarów do projektu." if not self.check_project else "Przekazano pomiary do projektu."
        self.where.configure(text=place)
        self.card.configure(
            text=("⚠  " if missing or s["issue"] else "")+f"{heading} · {elements}{repeat}\n{self.describe_step(s)} · {p['system']} · {p['level']} · {p['timing']}\n{note}"
        )

    def persist(self, p):
        self.store.save(p)
        self.p = p
        self.render()

    def change(self, func, *args):
        p = deepcopy(self.p)
        func(p, *args)
        self.persist(p)

    def select(self, code):
        p = self.p
        if code not in [step["step_id"] for step in plan.group(p, p["current"])]:
            group = plan.group(p, p["current"])
            if any(s["pick"] for s in group):
                if self.ask("Dane czekają na zapis. Zapisać tę pozycję przed przejściem dalej?"):
                    self.capture()
                return
            gaps = [profiles.step_label(s) for s in group if not plan.saved(s) and not s["deferred"]]
            if (
                gaps
                and p["state"] == plan.ACTIVE
                and not self.ask("Pozostały " + ", ".join(gaps) + ". Przejść mimo braków?")
            ):
                return
        self.persist(dict(p, current=code))
        if self.items and not self.candidates_visible:self.list_view(True)

    def next_missing(self):
        code = next((k for k, s in self.p["steps"].items() if not plan.saved(s)), None)
        if code:
            self.select(code)
        else:
            self.msg.set("Nie ma braków.")

    def defer(self):
        code = self.p["current"]
        if plan.saved(self.p["steps"][code]):
            raise ValueError("Ten krok ma już zapis.")
        self.change(plan.clear, code, True)

    def pause(self):
        if self.p["state"] == plan.ACTIVE:
            self.disconnect()
            self.change(plan.transition, plan.PAUSED)
            self.msg.set("Pauza. Niezapisane przebiegi muszą pozostać w REW.")
        else:
            self.verify("resume")

    def finish(self):
        self.verify("finish")

    def disconnect(self):
        self.reader.cancel()
        self.ready_code = None
        self.running = self.fresh = self.pending = False
        if self.view=="plan" and hasattr(self,"stop_read"):self.stop_read.pack_forget()
        if self.view == "plan" and self.session:
            self.origin_label.configure(text="REW · lista nieaktualna. Połącz ponownie.")

    def address_changed(self, *args):
        self.disconnect()
        self.session = None
        self.rows = []
        self.populate([])

    def connect(self):
        normalise_api_url(self.url.get())
        self.disconnect()
        self.ignored.clear()
        self.populate([])
        self.running = True
        self.stop_read.pack(side="right",padx=4)
        self.attempt = 0
        self.next_read = 0
        self.reconnect = True
        self.origin_label.configure(text="Łączenie z REW…")

    def monitor(self):
        if not self.running:
            return
        reply = self.reader.result()
        if reply is not None:
            self.pending = False
            session, version, rows, error = reply
            if error:
                self.fresh = False
                self.ready_code = None
                self.attempt += 1
                self.reconnect = True
                if session:
                    session.stale(str(error))
                self.running = isinstance(error, REWApiError) and self.attempt < 3
                self.origin_label.configure(
                    text="REW · lista nieaktualna. " + ("Ponawiam…" if self.running else "Połącz ponownie.")
                )
                if not self.running:self.stop_read.pack_forget()
                self.msg.set("Nie można pobrać aktualnej listy. Zapisane pomiary pozostały w planie.")
            else:
                before = self.session.data["version"] if self.session else None
                labels, missing = session.accept(rows, version)
                self.session = session
                self.rows = rows
                self.fresh = not missing
                self.attempt = 0
                state = "Potwierdzam brak wpisów…" if missing else session.summary()
                self.origin_label.configure(text=f"{state} · odczyt {session.last_time()}")
                data = [(plan.api_item(r, session), label) for r, label in zip(rows, labels)]
                conflicts = {i["uuid"] for i, label in data if label.startswith("Sprawdź")}
                if conflicts:
                    p = deepcopy(self.p)
                    for code, step in p["steps"].items():
                        if (
                            step["pick"]
                            and step["pick"].get("kind") == "REW"
                            and step["pick"].get("uuid") in conflicts
                        ):
                            plan.event(
                                p, "Konflikt tożsamości. Wskaż ponownie", code, previous=step["pick"]
                            )
                            step["pick"] = None
                    if p != self.p:
                        self.persist(p)
                for item, label in data:
                    if label.startswith("Sprawdź"):
                        item["uuid"] = None
                self.populate(data, not self.reconnect and before == version)
                self.reconnect = False
            self.next_read = time.monotonic() + self.interval
        if not self.pending and not self.reader.busy and time.monotonic() >= self.next_read:
            sources = {s["id"]: s for s in self.host.project["sources"]}
            self.pending = self.reader.start(
                self.project_id, self.url.get(), deepcopy(sources), self.session, self.reconnect
            )

    def populate(self, rows, retain=False):
        was_empty=not self.items
        selected = self.selected() if retain else None
        scroll = self.table.yview()[0]
        self.items = {}
        self.table.delete(*self.table.get_children())
        for i, (item, label) in enumerate(rows):
            key = item.get("uuid") or item.get("trace_id")
            if key and key in self.ignored:
                continue
            self.items[str(i)] = item
            self.table.insert(
                "",
                "end",
                iid=str(i),
                values=(item["title"], ROLE_LABELS.get(item["hint"],item["hint"] or "—"), label, item["date"] or "—"),
            )
            if (
                selected
                and key
                and key == selected.get("uuid")
                and item["signature"] == selected["signature"]
            ):
                self.table.selection_set(str(i))
        if retain:
            self.table.yview_moveto(scroll)
        if not retain or was_empty or not self.items:self.list_view(bool(self.items))

    def selected(self):
        return next((self.items.get(k) for k in self.table.selection()), None)

    def ignore(self):
        item = self.selected()
        if not item:
            return
        self.ignored.add(item.get("uuid") or item.get("trace_id"))
        self.table.delete(*self.table.selection())
        self.change(plan.event, "Pominięto propozycję", self.p["current"], reason=item["title"])

    def choose_file(self, path=None):
        path = path or filedialog.askopenfilename(
            parent=self.window, filetypes=[("Pomiary REW", "*.mdat *.json")]
        )
        if not path:
            return
        self.disconnect()
        self.session = None
        self.ignored.clear()
        self.populate([])
        self.worker(
            "file", lambda cancel, emit: db.inspect_file(path, self.host.project), "Sprawdzanie źródła…"
        )

    def pick(self):
        item = self.selected()
        if not item:
            raise ValueError("Wybierz przebieg z listy.")
        if self.p["state"] != plan.ACTIVE:
            raise ValueError("Najpierw wznów plan.")
        if item["kind"] == "REW" and not self.fresh:
            raise ValueError("Lista jest nieaktualna. Połącz ponownie.")
        code = self.p["current"]
        step = self.p["steps"][code]
        win = tk.Toplevel(self.window)
        win.title("Sprawdź przypisanie")
        win.transient(self.window)
        win.grab_set()
        body = ttk.Frame(win, padding=14)
        body.pack(fill="both", expand=True)
        conflict = plan.conflict(step, item)
        role=ROLE_LABELS.get(step["role"],step["role"])
        info = f"{step['microphone']} · {role} · {self.describe_step(step)}\n{item['title']} · {item['date'] or 'brak daty'}\n{conflict}"
        if step["proof"]:
            info += "\nWymiana. Poprzedni zapis zostanie zachowany w historii."
        ttk.Label(body, text=info, wraplength=min(580, self.window.winfo_screenwidth() - 110)).pack(
            anchor="w"
        )
        origin = tk.StringVar(win)
        reason = tk.StringVar(win)
        confirmed = tk.BooleanVar(win)
        ready = tk.BooleanVar(win, self.ready_code == code)
        ttk.Label(body, text="Pochodzenie wpisu").pack(anchor="w", pady=(6, 2))
        ttk.Combobox(body, values=plan.ORIGINS, textvariable=origin, state="readonly").pack(fill="x")
        if conflict:
            ttk.Label(body, text="Jeżeli nazwa jest błędna, wyjaśnij rozbieżność.").pack(anchor="w")
            ttk.Entry(body, textvariable=reason).pack(fill="x", pady=4)
        ttk.Checkbutton(
            body,
            variable=confirmed,
            text="Potwierdzam miejsce, stronę, warunki planu i niezależność zapisu.",
        ).pack(anchor="w", pady=6)
        ttk.Checkbutton(
            body, variable=ready, text="Pomiar bieżący · sprawdziłem mikrofon, tor, kanał i gotowość."
        ).pack(anchor="w")

        def submit():
            try:
                if item["kind"] == "REW" and (
                    not self.fresh
                    or self.selected() != item
                    and (
                        not self.selected()
                        or self.selected().get("uuid") != item["uuid"]
                        or self.selected().get("signature") != item["signature"]
                    )
                ):
                    raise ValueError("Wybór stracił aktualność. Wróć do listy.")
                self.change(
                    plan.assign, code, item, origin.get(), confirmed.get(), reason.get(), ready.get()
                )
                self.ready_code = None
                self.render()
                self.table.selection_remove(*self.table.selection())
                self.msg.set(f'Wskazano pomiar. Aby zapisać dane, wybierz „{self.save_button["text"]}”.')
                win.destroy()
            except Exception as exc:
                messagebox.showerror("Przypisanie", str(exc), parent=win)

        ttk.Button(body, text="Przypisz do kroku", command=submit).pack(side="right", pady=7)
        ttk.Button(body, text="Wróć", command=win.destroy).pack(side="left", pady=7)
        win.bind("<Escape>", lambda e: win.destroy())
        win.wait_window()
        if not self.closed:
            self.window.grab_set()

    def capture(self, recover=False, *, together=False, diagnostic=False):
        code = self.p["current"]
        if not recover:
            group = plan.group(self.p, code)
            missing = [s["step_id"] for s in group if not s["pick"] and not plan.saved(s)]
            picks = [s["pick"] for s in group if s["pick"]]
            if not picks and not together:
                raise ValueError("Najpierw przypisz przebieg do pozycji.")
            if (together or any(a["kind"] == "REW" for a in picks)) and not self.fresh:
                raise ValueError("Połącz się z REW i odśwież listę.")
            if together:
                if not self.ask(
                    "Pobrać ponownie tę grupę ze wszystkich wskazanych oryginałów w REW? Poprzednie zapisy pozostaną w historii."
                ):
                    return
            elif missing:
                text = f"Zapisać {len(picks)} i odłożyć {len(missing)} braków?"
                if profiles.extended(self.p):
                    text += " Do przekazania będzie potrzebny jeden plik dla całej grupy."
                if not self.ask(text):
                    return
            p = deepcopy(self.p)
            for s in plan.group(p, code):
                if s["step_id"] in missing:
                    s["deferred"] = True
            state = None
            step = p["steps"][code]
            if profiles.raw(p) and not diagnostic:
                if step["block"] == "RAW":
                    raw_gain = profiles.level_for(self.host.project, "raw")
                    state = confirm_raw(
                        self.window, len(group) if together else len(picks), step["microphone"], raw_gain
                    )
                    if state is None:
                        return
                    profiles.check_state(step, state, self.host.project)
                else:
                    start = profiles.level_for(self.host.project, "raw")
                    end = profiles.level_for(self.host.project, "listening")
                    if not self.ask(
                        f"{step['microphone']} · SUB {start:g} → {end:g} dB. Potwierdzasz tę samą sesję, tor, pozycję, głośność główną i metodę odniesienia czasu? Zmienił się tylko poziom SUB."
                    ):
                        return
                    state = profiles.bridge_state(step, self.host.project, True)
            db.start_capture(p, code, state, together)
            self.persist(p)
        p = deepcopy(self.p)
        project = deepcopy(self.host.project)
        folder = self.store.folder
        rows = list(self.rows)
        session = deepcopy(self.session.data) if self.session else None
        self.worker(
            "capture",
            lambda cancel, emit: db.capture(p, project, folder, rows, session, emit, cancel, recover),
            "Sprawdzanie i zapis pozycji…",
        )

    def verify(self, kind="check", p=None):
        data = deepcopy(self.p if p is None else p)
        project = deepcopy(self.host.project)
        self.worker(kind, lambda cancel, emit: db.recheck(data, project), "Sprawdzanie zapisanych źródeł…")

    def locate(self):
        p = deepcopy(self.p)
        b = p["steps"][p["current"]]["proof"]
        if not b:
            raise ValueError("Wybierz zapisany krok.")
        if b.get("source_id"):
            raise ValueError("Wskaż przeniesiony plik w zakładce Pomiary.")
        path = filedialog.askopenfilename(parent=self.window, filetypes=[("Pomiary", "*.mdat *.json")])
        if not path:
            return
        for s in p["steps"].values():
            if s["proof"] and s["proof"]["sha256"] == b["sha256"]:
                s["proof"]["path"] = path
        plan.event(p, "Wskazano plik", p["current"])
        self.verify("locate", p)

    def update_project(self, project):
        warning = db.commit_project(self.host.path, self.host.project, project)
        if self.host.project != project:
            self.host.project = project
            self.host.latest = self.host.design_result = self.host.compare_result = None
            self.host.time_result = self.host.full_result = None
            self.host.refresh()
        if warning:
            messagebox.showwarning("Projekt", warning, parent=self.window)

    def correct(self):
        code = self.p["current"]
        s = self.p["steps"][code]
        if not s["proof"]:
            raise ValueError("Wybierz zapisany krok. Wskazanie możesz cofnąć osobno.")
        source_id = s["proof"].get("source_id")
        if not source_id and not self.ask(
            "Oznaczyć zapis jako błędny? Aby wymienić poprawny zapis, wybierz nowy przebieg i kliknij „Przypisz”."
        ):
            return
        reason = simpledialog.askstring(
            "Korekta " + code, "Podaj powód wycofania zapisu.", parent=self.window
        )
        if not reason:
            return
        updated = deepcopy(self.host.project)
        source = next((x for x in updated["sources"] if x["id"] == source_id), None)
        p = deepcopy(self.p)
        if source:
            if not self.ask(
                "Wycofać potwierdzenie mapowania całego pliku w projekcie? Wymaga to ponownego sprawdzenia pozostałych przypisań i wyników."
            ):
                return
            source["mapping_confirmed"] = False
            changed(updated)
            self.update_project(updated)
            for row in p["steps"].values():
                if row["proof"] and row["proof"].get("source_id") == source_id:
                    row["issue"] = "Potwierdź przypisanie w Pomiarach."
        plan.reject(p, code, reason)
        self.persist(p)

    def transfer(self):
        p = deepcopy(self.p)
        project = deepcopy(self.host.project)

        def prepare(cancel, emit):
            db.recheck(p, project)
            if any(s["issue"] for s in p["steps"].values()):
                return p, None, []
            updated, lines = db.prepare_transfer(p, project)
            return p, updated, lines

        self.worker("transfer", prepare, "Kontrola plików i przypisań…")

    def apply_transfer(self, result):
        original=self.context()
        p, project, lines = result
        if not project:
            self.persist(p)
            raise ValueError("Sprawdź zakwestionowane przypisania.")
        if profiles.raw(p):
            label = f"Projektowanie · {p['design']} · Bazowe · potwierdzenie RAW i odniesienia czasu"
            if p["bridge"]:
                label += f"\nZmiana poziomu SUB · {profiles.level_for(project, 'raw'):g} → {profiles.level_for(project, 'listening'):g} dB"
                label += "\nPrzekazując oba pliki, potwierdzasz wspólną sesję, tor, pozycję mikrofonu, głośność główną i odniesienie czasu dla obu poziomów."
        else:
            label = self.host.config_label(p["key"]) + " · " + p["stage"]
            if p.get("key_b"):
                label = "A · " + label + "   B · " + self.host.config_label(p["key_b"])
        text = label + "\n" + plan.summary(p) + "\n\n" + "\n".join(lines)
        prompt = "Potwierdź i przekaż do Pomiarów tylko sprawdzone przypisania. Zmiana źródeł unieważni zależne wyniki."
        if profiles.extended(p):
            win = show_text(self.window, "Przegląd przypisań", text + "\n\n" + prompt)
            accepted = []

            def accept():
                accepted.append(True)
                win.destroy()

            ttk.Button(win, text="Potwierdź i przekaż", command=accept).grid(
                row=1, column=0, sticky="w", padx=10
            )
            win.wait_window()
            if not accepted:
                return
        elif not self.ask(text + "\n\n" + prompt):
            return

        if self.context()!=original:
            raise ValueError("Plan lub projekt zmienił się. Ponownie przejrzyj przypisania.")

        def final_check(cancel, emit):
            db.recheck(p, project)
            if any(s["issue"] for s in p["steps"].values()):
                raise ValueError("Źródło uległo zmianie. Sprawdź pliki.")
            return p, project

        self.worker("commit", final_check, "Potwierdzanie zgodności źródeł…")

    def commit(self, result):
        p, project = result
        self.update_project(project)
        plan.event(p, "Potwierdzono przekazanie do Pomiarów")
        try:
            self.persist(p)
        except Exception as exc:
            raise ValueError(
                "Zapisano projekt. Nie zapisano historii planu. Powtórz przekazanie po sprawdzeniu plików. "
                + str(exc)
            ) from exc
        self.msg.set("Potwierdzono przypisania. Po zamknięciu planu program sprawdzi projekt.")
        self.check_project = True
        seen = set()
        for s in profiles.eligible(p):
            b = s["proof"]
            if not b or not b.get("control") or b["sha256"] in seen:
                continue
            seen.add(b["sha256"])
            try:
                source = db.find_source(project, b["sha256"])
                mon = Session(self.project_id, b["decision"]["url"])
                if mon.data["session"] != b["decision"]["session"]:
                    raise ValueError("Zmieniona sesja REW.")
                if not any(r["sha256"] == b["sha256"] for r in mon.data["imports"]):
                    control = json.loads(io_path(b["control"]).read_text("utf-8"))
                    if control["sha256"] != b["sha256"]:
                        raise ValueError("Niespójny raport.")
                    mon.imported(source, control)
                if self.session and self.session.path == mon.path:
                    self.session = mon
            except Exception as exc:
                self.msg.set("Zapisano projekt. Nie uzupełniono historii monitora. " + str(exc)[:120])

    def worker(self, kind, func, label):
        if self.job:
            return
        token = threading.Event()
        self.job = (kind, token, self.context())
        self.msg.set(label)
        self.cancel.pack(side="right", padx=5)
        if self.view == "plan":
            self.address.configure(state="disabled")
        self.reader.cancel()
        self.pending = False

        def emit(data):
            self.queue.put((token, "progress", data.get("message", "")))

        def run():
            try:
                while self.reader.busy:
                    if token.wait(0.04):
                        raise ValueError("Anulowano.")
                value = func(token.is_set, emit)
                self.queue.put((token, "done", value))
            except Exception as exc:
                self.queue.put((token, "error", str(exc)))

        threading.Thread(target=run, daemon=True).start()

    def context(self):
        return (
            self.host.project["id"],
            digest(self.host.project),
            str(self.host.path),
            self.p["plan_id"],
            self.p["revision"],
            self.url.get(),
        )

    def stop_job(self):
        if self.job:
            self.job[1].set()
            self.msg.set("Przerywanie… Wynik nie zostanie przyjęty.")
            if self.timer:
                self.window.after_cancel(self.timer)
                self.timer=self.window.after(10,self.tick)

    def abort_capture(self):
        p = deepcopy(self.p)
        plan.event(p, "Nie zatwierdzono odczytu", p["current"])
        p["operation"] = None
        self.persist(p)

    def result(self, kind, result):
        if kind == "file":
            src, items = result
            self.populate([(a, "Rekord " + str(a["position"])) for a in items])
            self.origin_label.configure(text=f"{src['name']} · {len(items)} przebiegów")
            self.msg.set("Wybierz krok i odpowiadający mu pomiar archiwalny.")
        elif kind == "capture":
            self.persist(result)
            self.msg.set(
                profiles.split_message(result)
                or (
                    "Dane diagnostyczne. Sprawdź warunki w podsumowaniu."
                    if any(s["issue"] for s in result["steps"].values())
                    else "Zapisano grupę. Uzupełnij brakujące pomiary." if plan.counts(result)[0]<plan.counts(result)[1]
                    else "Zapisano wszystkie pomiary. Przejrzyj przypisania."
                )
            )
        elif kind == "transfer":
            self.apply_transfer(result)
        elif kind == "commit":
            self.commit(result)
        else:
            p = result
            if kind == "locate" and p["steps"][p["current"]]["issue"]:
                raise ValueError("To nie jest oryginalny plik.")
            if kind == "resume":
                plan.transition(p, plan.ACTIVE)
            if kind == "finish":
                n, total, k = plan.counts(p)
                if k:
                    raise ValueError("Najpierw zapisz lub cofnij wskazania.")
                if not self.ask(plan.summary(p) + " Zakończyć sesję?"):
                    self.persist(p)
                    return
                plan.transition(p, plan.FINISHED if n == total else plan.PARTIAL)
                self.disconnect()
            self.persist(p)
            self.msg.set(plan.summary(p))
            if kind == "report":
                self.msg.set("Zapisano w folderze planu · " + self.store.write_report(p).name)
            if p["operation"]:
                if self.ask("Poprzedni zapis został przerwany. Sprawdzić dane i odzyskać po weryfikacji?"):
                    self.capture(True)
                else:
                    self.abort_capture()

    def tick(self):
        if self.closed:
            return
        try:
            if self.host.project["id"] != self.project_id:
                self.close(force=True)
                return
            if self.job:
                try:
                    token, status, value = self.queue.get_nowait()
                except Empty:
                    return
                kind, expected, context = self.job
                if token != expected:
                    return
                if status == "progress":
                    if not token.is_set():
                        self.msg.set(value)
                    return
                self.job = None
                self.cancel.pack_forget()
                self.address.configure(state="normal")
                if kind == "capture":
                    self.fresh = False
                    self.next_read = 0
                if token.is_set() or self.context() != context or status == "error":
                    if kind == "capture":
                        self.abort_capture()
                    if token.is_set() or context != self.context() and kind != "capture":
                        self.msg.set("Nie przyjęto wyniku. Sprawdź aktualny stan.")
                    else:
                        raise ValueError(
                            value if status == "error" else "Zmiana kontekstu. Odrzucono wynik."
                        )
                else:
                    self.result(kind, value)
            elif self.view == "plan":
                self.monitor()
        except Exception as exc:
            self.disconnect()
            self.error(exc)
        finally:
            if not self.closed:
                self.timer = self.window.after(15 if self.job and self.job[1].is_set() else 85, self.tick)

    def close(self, force=False):
        if self.closed:
            return
        if self.job:
            self.stop_job()
            if not force:
                return
        if not force and self.p:
            n, total, k = plan.counts(self.p)
            if k and not self.ask(
                f'Liczba wskazań do zapisania — {k}. Zamknąć bez zapisu danych? Aby je zapisać, wybierz „Nie”, a potem „{self.save_button["text"]}”.'
            ):
                return
            if self.p["state"] == plan.ACTIVE:
                try:
                    self.change(plan.transition, plan.PAUSED)
                except Exception as exc:
                    self.error(exc)
                    return
        self.closed = True
        self.disconnect()
        if self.timer:
            self.window.after_cancel(self.timer)
        if self.store:
            self.store.close()
        self.window.destroy()
        self.host.plan_dialog = None
        if not force and getattr(self, "check_project", False) and not self.host.job:
            self.host.start("check")
