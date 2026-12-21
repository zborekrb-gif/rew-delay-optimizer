"""Widok monitora w głównym oknie Pomiary. Tylko wątek Tk obsługuje widżety."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import time

from rew_api_client import (
    DEFAULT_REW_API_URL,
    REWApiError,
    REWConnectionError,
    REWApiMeasurement,
    stable_uuid,
    verify_measurement_state,
)
from rew_project import number, uid
from rew_session_monitor import session_path
from rew_session_data import report_text


def show_text(parent, title, text):
    win = tk.Toplevel(parent)
    win.title(title)
    win.transient(parent)
    win.geometry(
        f"{min(910, parent.winfo_screenwidth() - 60)}x{min(590, parent.winfo_screenheight() - 90)}"
    )
    win.columnconfigure(0, weight=1)
    win.rowconfigure(0, weight=1)
    view = tk.Text(win, wrap="word", padx=16, pady=14, font="TkDefaultFont", spacing3=4)
    bar = ttk.Scrollbar(win, command=view.yview)
    view.configure(yscrollcommand=bar.set)
    view.grid(row=0, column=0, sticky="nsew")
    bar.grid(row=0, column=1, sticky="ns")
    view.insert("1.0", text)
    view.configure(state="disabled")
    ttk.Button(win, text="Zamknij", command=win.destroy).grid(row=1, column=0, sticky="e", padx=10, pady=8)
    win.bind("<Escape>", lambda event: win.destroy())
    if parent.grab_current() is not None:
        win.grab_set()

        def restore(event):
            if event.widget == win and parent.winfo_exists():
                parent.grab_set()

        win.bind("<Destroy>", restore)
    return win


def confirm_raw(parent, count, microphone=None, sub_gain=None):
    win = tk.Toplevel(parent)
    win.transient(parent)
    win.title("Warunki wybranych pomiarów")
    win.grab_set()
    body = ttk.Frame(win, padding=15)
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    ttk.Label(
        body, text=f"Potwierdź warunki podczas zapisu wybranych pomiarów ({count}).", font="TkHeadingFont"
    ).grid(row=0, columnspan=2, sticky="w", pady=(0, 8))
    flags = {}
    groups = [
        (("diracOff", "crossoverOff", "peqOff"), "Dirac, zwrotnica i PEQ były wyłączone."),
        (("delaysZero", "polarityNormal"), "Opóźnienia wynosiły 0 ms. Polaryzacja była normalna."),
        (("relFilter120",), "Filtr REL był ustawiony na 120 Hz."),
        (("timingReferenceConsistent",), "W REW użyto tej samej metody odniesienia czasu."),
        (("microphoneStationary",), "Mikrofon pozostawał w jednym miejscu."),
    ]
    for i, (keys, label) in enumerate(groups, 1):
        v = tk.BooleanVar(win, False)
        flags.update({k: v for k in keys})
        ttk.Checkbutton(body, text=label, variable=v).grid(row=i, columnspan=2, sticky="w", pady=3)
    entries = []
    for i, caption in enumerate(("Miejsce mikrofonu", "Poziom MAIN [dB]", "Poziom SUB [dB]"), 6):
        ttk.Label(body, text=caption).grid(row=i, column=0, sticky="w", pady=4)
        entry = ttk.Entry(body, width=23)
        entry.grid(row=i, column=1, sticky="ew", padx=(10, 0))
        entries.append(entry)
    if microphone is not None:
        entries[0].insert(0, microphone)
        entries[0].configure(state="readonly")
        entries[2].insert(0, str(sub_gain))
    note = ttk.Label(
        body, wraplength=460, text="Jeżeli nie znasz warunków, wróć i wczytaj dane bez potwierdzania RAW."
    )
    note.grid(row=9, columnspan=2, sticky="ew", pady=8)
    result = []

    def submit():
        try:
            state = {
                "schemaVersion": 1,
                "userConfirmed": True,
                "raw": True,
                "microphone": entries[0].get().strip(),
                "mainGainDb": number(entries[1].get(), "Poziom MAIN"),
                "subGainDb": number(entries[2].get(), "Poziom SUB"),
                **{key: var.get() for key, var in flags.items()},
            }
            if not verify_measurement_state(state)[0] or not state["microphone"]:
                raise ValueError("Sprawdź wszystkie warunki i wpisz miejsce mikrofonu.")
            result.append(state)
            win.destroy()
        except ValueError as exc:
            note.configure(text=str(exc))

    ttk.Button(body, text="Wróć", command=win.destroy).grid(row=10, column=0, sticky="w")
    ttk.Button(
        body, text="Potwierdź i zapisz" if microphone else "Potwierdź i wczytaj", command=submit
    ).grid(row=10, column=1, sticky="e")
    win.bind("<Escape>", lambda e: win.destroy())
    win.wait_window()
    if parent.winfo_exists():
        parent.grab_set()
    return result[0] if result else None


class MonitorDialog:
    INTERVAL = 2.0
    ATTEMPTS = 3

    def __init__(self, host):
        from REWDO_GUI import table

        self.host = host
        self.project_id = host.project["id"]
        self.reader = host.session_reader
        self.reader.cancel()
        self.session = None
        self.rows = []
        self.labels = []
        self.requested = False
        self.running = self.fresh = self.importing = self.closed = self.pending = False
        self.reconnect = True
        self.reconcile = True
        self.suspended = False
        self.attempt = 0
        self.next_read = 0.0
        self.mdat = ""
        self.failure = ""
        self.timer = None
        win = self.window = host.dialog("Wczytaj z otwartego REW", "950x580")
        win.columnconfigure(0, weight=1)
        win.rowconfigure(2, weight=1)
        heading = ttk.Frame(win, padding=(14, 12, 14, 10))
        heading.grid(row=0, column=0, sticky="ew")
        heading.columnconfigure(1, weight=1)
        self.connection = ttk.Frame(heading)
        self.connection.grid(row=1,column=0,columnspan=4,sticky="ew",pady=(8,0))
        self.connection.columnconfigure(1,weight=1)
        ttk.Label(self.connection,text="Lokalny adres REW").grid(row=0,column=0,padx=(0,8))
        self.url = tk.StringVar(win, DEFAULT_REW_API_URL)
        self.address = ttk.Entry(self.connection, textvariable=self.url, width=25)
        self.address.grid(row=0, column=1, sticky="ew")
        self.version = ttk.Label(self.connection)
        self.version.grid(row=0,column=2,padx=6)
        self.connection.grid_remove()
        self.settings=ttk.Button(heading,text="Ustawienia połączenia",command=self.toggle_settings)
        self.settings.grid(row=0,column=0,sticky="w")
        self.once = ttk.Button(heading, text="Połącz", command=self.refresh)
        self.once.grid(row=0, column=2, padx=7)
        self.toggle = ttk.Button(heading, text="Włącz monitorowanie", command=self.toggle_running)
        self.toggle.grid(row=0, column=3)
        info = ttk.Frame(win, style="Guide.TFrame", padding=(12, 9))
        info.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 9))
        info.columnconfigure(0, weight=1)
        self.notice = ttk.Label(
            info,
            text="Uruchom API w REW i połącz się. Monitor tylko odczytuje dane.",
            style="GuideTitle.TLabel",
            wraplength=800,
        )
        self.notice.grid(row=0, column=0, sticky="ew")
        self.detail = ttk.Label(
            info,
            text="Pierwsza pełna lista będzie punktem odniesienia.",
            style="Guide.TLabel",
            wraplength=800,
        )
        self.detail.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        info.bind(
            "<Configure>",
            lambda e: [w.configure(wraplength=max(240, e.width - 36)) for w in (self.notice, self.detail)],
        )
        self.table = table(
            win,
            [
                ("name", "Nazwa w REW", 380),
                ("change", "Zmiana", 180),
                ("range", "Pasmo [Hz]", 116),
                ("date", "Data w REW", 140),
            ],
            10,
        )
        style = ttk.Style(win)
        style.map(
            "Session.Treeview", background=[("selected", "#14546b")], foreground=[("selected", "#ffffff")]
        )
        self.table.configure(selectmode="extended", style="Session.Treeview")
        self.table.bind("<Configure>", self.resize_table, add="+")
        self.table.column("name", stretch=True, minwidth=150)
        for k in ("change", "range", "date"):
            self.table.column(k, stretch=False)
        self.table.tag_configure("new", foreground="#006251")
        self.table.tag_configure("review", foreground="#864a00")
        self.table.grid(row=2, column=0, sticky="nsew", padx=12)
        options = ttk.Frame(win, padding=(12, 8))
        options.grid(row=3, column=0, sticky="ew")
        options.columnconfigure(2, weight=1)
        self.raw = tk.BooleanVar(win, False)
        self.raw_box = ttk.Checkbutton(options, text="Potwierdź warunki pomiarów bazowych", variable=self.raw)
        self.raw_box.grid(row=0, column=0, padx=(0, 12), sticky="w")
        self.compare = ttk.Button(options, text="Porównaj z MDAT…", command=self.pick_mdat)
        self.compare.grid(row=0, column=1)
        self.compare_label = ttk.Label(options, text="Opcjonalnie", wraplength=265)
        self.compare_label.grid(row=0, column=2, sticky="w", padx=(8, 0))
        options.bind(
            "<Configure>",
            lambda e: self.compare_label.configure(
                wraplength=max(
                    95, e.width - self.compare.winfo_reqwidth() - self.raw_box.winfo_reqwidth() - 45
                )
            ),
        )
        buttons = ttk.Frame(win, padding=(12, 0, 12, 12))
        buttons.grid(row=4, column=0, sticky="ew")
        buttons.columnconfigure(1, weight=1)
        self.history = ttk.Button(buttons, text="Historia", command=self.show_history)
        self.history.grid(row=0, column=0)
        self.count = ttk.Label(buttons, text="Zaznaczono 0")
        self.count.grid(row=0, column=1, sticky="w", padx=10)
        self.exit = ttk.Button(buttons, text="Zamknij", command=self.close)
        self.exit.grid(row=0, column=2, padx=6)
        self.fetch = ttk.Button(
            buttons, text="Wczytaj zaznaczone", command=self.import_rows, style="Primary.TButton"
        )
        self.fetch.grid(row=0, column=3)
        self.table.bind("<<TreeviewSelect>>", lambda event: self.controls())
        self.url.trace_add("write", self.change_address)
        win.minsize(min(760, win.winfo_screenwidth() - 60), min(455, win.winfo_screenheight() - 90))
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda event: self.close())
        win.bind("<F5>", lambda event: self.refresh())
        self.table.bind("<Control-a>", self.select_all)
        self.table.bind("<Control-A>", self.select_all)
        win.bind("<Control-Return>", lambda event: self.import_rows())
        self.controls()
        self.tick()

    def select_all(self, event):
        self.table.selection_set(self.table.get_children())
        return "break"

    def resize_table(self, event):
        widths = (0.21, 0.13, 0.19)
        for k, fraction in zip(("change", "range", "date"), widths):
            width = max(96, int((event.width - 8) * fraction))
            if abs(self.table.column(k, "width") - width) > 2:
                self.table.column(k, width=width)
        target = max(165, int((event.width - 8) * 0.47))
        if abs(self.table.column("name", "width") - target) > 10:
            self.table.column("name", width=target)

    def toggle_settings(self):
        if self.connection.winfo_manager():
            self.connection.grid_remove()
            self.settings.configure(text="Ustawienia połączenia")
        else:
            self.connection.grid()
            self.settings.configure(text="Ukryj ustawienia")

    def controls(self):
        if self.closed:
            return
        n = len(self.table.selection())
        conflict=self.conflicts()
        self.count.configure(text=f"Zaznaczono {n} z {len(self.rows)}" if self.fresh else
                             "Lista nieaktualna" if self.rows else "Brak aktualnej listy")
        if conflict:self.count.configure(text="Konflikt tożsamości pomiaru")
        self.once.configure(style="TButton" if self.fresh else "Primary.TButton")
        self.fetch.configure(style="Primary.TButton" if self.fresh and n else "TButton")
        self.fetch.configure(
            state="normal"
            if n and not conflict and self.fresh and not self.pending and not self.importing and not self.suspended
            else "disabled"
        )
        self.once.configure(
            text="Ponów" if self.failure else "Odśwież" if self.session else "Połącz",
            state="disabled" if self.pending or self.importing else "normal",
        )
        self.toggle.configure(
            text="Zatrzymaj monitorowanie" if self.running else "Włącz monitorowanie",
            state="disabled" if self.importing else "normal",
        )
        self.history.configure(
            text="Nowa sesja…" if self.failure and self.session is None else "Historia",
            state="normal" if (self.session or self.failure) and not self.importing else "disabled",
        )
        for widget in (self.address, self.compare, self.raw_box):
            widget.configure(state="disabled" if self.importing else "normal")
        self.exit.configure(text="Przerwij pobieranie" if self.importing else "Zamknij")

    def change_address(self, *unused):
        self.version.configure(text="")
        self.stop()
        self.session = None
        self.rows = []
        self.labels = []
        self.raw.set(False)
        self.mdat = ""
        self.compare.configure(text="Porównaj z MDAT…")
        self.compare_label.configure(text="Opcjonalnie")
        self.failure = ""
        self.table.delete(*self.table.get_children())
        self.notice.configure(text="Adres zmieniony. Połącz się ponownie.")
        self.detail.configure(text="Wybór pomiarów wyczyszczono.")
        self.controls()

    def stop(self):
        self.reader.cancel()
        self.running = self.pending = self.requested = self.fresh = False
        self.reconnect = True
        self.reconcile = True
        self.attempt = 0
        self.controls()

    def toggle_running(self):
        if self.running:
            self.stop()
            self.notice.configure(text="Monitorowanie zatrzymane. Lista nieaktualna.")
            self.detail.configure(text="Odśwież przed wczytaniem.")
        elif not self.importing:
            self.running = True
            if not self.pending:
                self.refresh()
            self.controls()

    def refresh(self):
        if self.importing or self.pending or self.suspended:
            return
        self.attempt = 0
        self.requested = True
        self.next_read = 0.0
        self.reconnect = True
        self.fresh = False
        self.controls()

    def tick(self):
        if self.closed:
            return
        if self.host.project["id"] != self.project_id:
            self.close(force=True)
            return
        try:
            reply = self.reader.result()
            if reply is not None:
                self.pending = False
                self.receive(*reply)
            if (
                (self.running or self.requested)
                and not self.pending
                and not self.suspended
                and not self.reader.busy
                and not self.importing
                and time.monotonic() >= self.next_read
            ):
                self.requested = False
                sources = {
                    s["id"]: {"path": s["path"], "sha256": s["sha256"]}
                    for s in self.host.project["sources"]
                }
                self.pending = self.reader.start(
                    self.project_id, self.url.get(), sources, self.session, self.reconnect
                )
                if self.reconnect:
                    self.notice.configure(
                        text="Łączenie z REW…"
                        if not self.attempt
                        else f"Ponawianie połączenia ({self.attempt + 1}/{self.ATTEMPTS})…"
                    )
                self.controls()
        except Exception as exc:
            self.stop()
            self.failure = str(exc)
            self.notice.configure(text="Wstrzymano odczyt. Lista nieaktualna.")
            self.detail.configure(text=str(exc)[:240])
            self.controls()
        if not self.closed:
            self.timer = self.window.after(90, self.tick)

    def receive(self, session, version, rows, error):
        self.session = session
        self.next_read = time.monotonic() + self.INTERVAL
        if error is not None:
            self.fresh = False
            self.reconnect = True
            self.reconcile = True
            self.failure = str(error)
            self.attempt += 1
            if session:
                session.stale(self.failure[:350])
            retry = isinstance(error, REWApiError) and self.attempt < self.ATTEMPTS
            self.requested = retry
            if not retry:
                self.running = False
            if session and not self.rows and session.data["rows"]:
                # Zapis sprzed przerwy służy wyłącznie do podglądu nazw.
                self.rows = [REWApiMeasurement(uuid="", title=r["title"]) for r in session.data["rows"]]
                self.labels = ["Nieaktualna"] * len(self.rows)
                for i, row in enumerate(self.rows):
                    self.table.insert("", "end", iid=str(i), values=(row.title, "Nieaktualna", "—", "—"))
            if "Niepełna lista" in self.failure:
                message = "Odczytano tylko część listy. Wczytywanie wstrzymane."
            elif isinstance(error, REWConnectionError):
                message = "Brak połączenia z REW."
            elif session is None:
                message = "Nie można otworzyć sesji."
            else:
                message = "Nie udało się odczytać odpowiedzi REW."
            if self.rows:
                message += " Lista nieaktualna."
            self.notice.configure(text=message)
            last = (
                "Ostatni pełny odczyt " + session.last_time() + " · "
                if session and session.data["time"]
                else ""
            )
            self.detail.configure(
                text=(
                    last
                    + ("Ponawiam…" if retry else "Sprawdź adres i wybierz Ponów.")
                )
            )
            self.controls()
            return
        previous = session.data
        reconcile = previous["rows"] is not None and (self.reconcile or previous["version"] != version)
        self.reconcile = False
        labels, missing = session.accept(rows, version)
        chosen = {stable_uuid(self.rows[int(i)]) for i in self.table.selection()}
        chosen.discard(None)
        if reconcile:
            chosen.clear()
        for index in self.table.selection():
            if not stable_uuid(self.rows[int(index)]) or self.labels[int(index)].startswith("Sprawdź"):
                self.table.selection_remove(index)
        if rows != self.rows or labels != self.labels or reconcile:
            scroll = self.table.yview()[0]
            self.table.delete(*self.table.get_children())
            for i, (row, label) in enumerate(zip(rows, labels)):
                band = (
                    f"{row.start_freq:g}–{row.end_freq:g}"
                    if row.start_freq is not None and row.end_freq is not None
                    else "—"
                )
                tag = "review" if label.startswith("Sprawdź") else "new" if label == "Nowy w REW" else ""
                self.table.insert(
                    "", "end", iid=str(i), values=(row.title, label, band, row.date or "—"), tags=(tag,)
                )
                if stable_uuid(row) in chosen and tag != "review":
                    self.table.selection_add(str(i))
            self.table.yview_moveto(scroll)
        self.rows, self.labels = rows, labels
        self.reconnect = False
        self.failure = ""
        self.attempt = 0
        self.fresh = not missing
        self.notice.configure(text=session.summary())
        extras = []
        if missing:
            extras.append(f"Brakuje {len(missing)} wpisów. Potwierdź listę przez odświeżenie.")
        elif reconcile:
            extras.append("Sprawdź zmiany i zaznacz pomiary ponownie.")
        if session.warnings:
            extras.append(session.warnings[0])
        self.version.configure(text=version)
        self.detail.configure(text=" · ".join(["Odczyt " + session.last_time()] + extras))
        self.controls()

    def pick_mdat(self):
        if self.mdat:
            self.mdat = ""
        else:
            self.mdat = filedialog.askopenfilename(
                parent=self.window, title="Ten sam zestaw z REW", filetypes=[("Plik REW", "*.mdat")]
            )
        self.compare.configure(text="Odłącz MDAT" if self.mdat else "Porównaj z MDAT…")
        name = Path(self.mdat).name
        self.compare_label.configure(
            text=(name[:32] + "…" + name[-12:] if len(name) > 46 else name) or "Opcjonalnie"
        )

    def show_history(self):
        if self.session is None:
            if self.pending or self.reader.busy:
                return
            try:
                path = session_path(self.project_id, self.url.get())
                if path.exists() and messagebox.askyesno(
                    "Nowa sesja",
                    "Zachować poprzedni plik jako kopię i rozpocząć nową sesję?",
                    parent=self.window,
                ):
                    path.rename(path.with_suffix("." + uid() + ".bak"))
                    self.refresh()
            except (OSError, ValueError) as exc:
                messagebox.showerror("Nie utworzono sesji", str(exc), parent=self.window)
            return
        data = self.session.data
        lines = ["Historia sesji · czas UTC", data["url"], *self.session.warnings]
        for item in reversed(data["history"]):
            lines.append("\n" + item["time"] + "  " + item.get("error", item.get("version", "")))
            for label, key, title in item.get("events", []):
                lines.append(f"{label} · {title}  {key}")
        for item in reversed(data["imports"]):
            from rew_session_data import technical_report_text
            lines.extend(["", item["path"], technical_report_text(item["report"])])
        show_text(self.window, "Historia odczytów i migawek", "\n".join(lines))

    def conflicts(self):
        return any(self.rows[int(i)].duplicate_uuid or
                   (stable_uuid(self.rows[int(i)]) and self.labels[int(i)].startswith("Sprawdź"))
                   for i in self.table.selection() if int(i)<len(self.rows))

    def import_rows(self):
        if (
            self.importing
            or self.pending
            or self.reader.busy
            or self.suspended
            or not self.fresh
            or self.conflicts()
            or self.host.job
        ):
            return
        selected = [self.rows[int(i)] for i in self.table.selection()]
        if not selected or self.host.project["id"] != self.project_id:
            return
        self.suspended = True
        try:
            state = confirm_raw(self.window, len(selected)) if self.raw.get() else {}
            if state is None:
                return
            data = self.session.data
            self.stop()
            self.importing = True
            self.notice.configure(text="Sprawdzanie wyboru i pobieranie danych…")
            self.detail.configure(text="Odczyt listy wstrzymany na czas importu.")
            self.host.start(
                "api_import",
                dict(
                    url=data["url"],
                    version=data["version"],
                    session_id=data["session"],
                    measurements=[asdict(m) for m in selected],
                    state=state,
                    mdat=self.mdat,
                ),
            )
            if not self.host.job:
                self.failed("Nie udało się rozpocząć importu.")
        finally:
            self.suspended = False
            self.controls()

    def failed(self, reason):
        self.importing = False
        self.stop()
        self.failure = reason
        self.notice.configure(text="Nie dodano pomiarów do projektu. Lista nieaktualna.")
        self.detail.configure(text=reason[:300])
        self.controls()
        try:
            self.session.stale(reason[:350])
        except (OSError, ValueError) as exc:
            self.detail.configure(text=f"{reason[:140]} Nie zapisano sesji. {exc}")

    def close(self, force=False):
        if self.closed:
            return
        if self.importing and not force:
            self.host.cancel()
            self.notice.configure(text="Zatrzymywanie pobierania…")
            return
        self.closed = True
        self.reader.cancel()
        if self.timer:
            self.window.after_cancel(self.timer)
        self.window.destroy()
        if self.host.api is self:
            self.host.api = None
