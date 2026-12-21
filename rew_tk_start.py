"""Inicjalizacja głównego okna bez ponownego uruchamiania logiki aplikacji."""

from __future__ import annotations

import gc
import logging
import threading
import time
import tkinter as tk

LOG = logging.getLogger("rewdo.tk")


def library_error(exc):
    message = str(exc).casefold()
    return (
        'invalid command name "tcl_findlibrary"' in message
        or ("can't find a usable" in message and ("init.tcl" in message or "tk.tcl" in message))
        or (
            "couldn't read file" in message
            and any(x in message for x in ("init.tcl", "auto.tcl", "tk.tcl"))
        )
    )


class ApplicationRoot(tk.Tk):
    """Only retry a failed Tcl/Tk bootstrap, before the project or workers exist."""

    def __init__(self):
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError("Okno REWDO wymaga głównego wątku.")
        for attempt in range(3):
            try:
                super().__init__()
                if not self.tk.call("info", "commands", "ttk::style"):
                    raise tk.TclError("Brak kontrolek ttk w bibliotece Tk.")
                return
            except tk.TclError as exc:
                if self.__dict__.get("tk") is not None:
                    # Tcl initialized but the window failed during Tk setup.
                    try:
                        tk.Tk.destroy(self)
                    except tk.TclError:
                        pass
                    self.tk = None
                if not library_error(exc):
                    raise
                if attempt == 2:
                    raise tk.TclError(
                        "Nie można uruchomić Tcl/Tk po trzech próbach. Sprawdź instalację Pythona z Tk "
                        "oraz dostęp do bibliotek Tcl/Tk. Projekt nie został otwarty."
                    ) from exc
                LOG.warning("Nie udało się wczytać biblioteki Tcl/Tk (próba %d). Ponawiam.", attempt + 1)
            gc.collect()
            time.sleep((0.08, 0.25)[attempt])
