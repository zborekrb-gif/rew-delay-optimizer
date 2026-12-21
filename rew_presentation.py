"""Jedno źródło opisów ekranowych i podsumowań. Bez obliczeń akustycznych."""
from dataclasses import dataclass
import json
from rew_app_metadata import APP_VERSION
from rew_project import fingerprint, active_config
from rew_guidance import ROLE_LABELS

GROUPS = (("check", "verify", "import", "api_import"), ("standard", "custom"), ("compare", "full_compare"))
NAMES = dict(check="Kontrola pomiarów", verify="Sprawdzenie ustawienia", standard="Dobór ustawień",
             custom="Własna zwrotnica", compare="Porównanie poziomów", full_compare="Porównanie po Dirac",
             time_compare="Czas wybrzmiewania", export="Pliki do próby", api_import="Odczyt z REW")
NAMES["import"] = "Wczytywanie pliku"


@dataclass(frozen=True)
class Notice:
    title: str
    reason: str
    action: str
    warn: bool = False


def fits(project, result, page, pair=None):
    if not result or result.get("task") not in GROUPS[page] or result.get("fingerprint") != fingerprint(project):
        return False
    if page != 2:
        return True
    args = result.get("full_request") or result.get("comparison_request") or {}
    actual = (result.get("config_a", args.get("a")), result.get("config_b", args.get("b")),
              result.get("stage", args.get("stage", "Po Dirac")))
    if actual != pair or not all(pair):
        return False
    if result.get("task") == "full_compare":
        saved = project["ui"].get("full_comparison") or {}
        if not args or any(saved.get(k) != v for k,v in args.items()):
            return False
        src = next((s for s in project["sources"] if s["id"] == args.get("source_id")), None)
        return bool(src and saved.get("source_sha256") == src["sha256"]
                    and saved.get("assignment_fingerprint") == result["fingerprint"])
    return True


def describe(r):
    task, status = r.get("task"), r.get("status")
    fault = r.get("issue") or {}
    if status=="cancelled":
        return Notice("Przerwano zadanie","Brak wyniku. Możesz ponownie uruchomić zadanie.", "retry")
    if status in ("running","error"):
        return Notice({"error":"Nie udało się zakończyć zadania",
                       "running":"Brak ukończonego wyniku"}[status],
                      "Nie można użyć tego wyniku. Sprawdź dane i ponów zadanie.", "retry", True)
    if fault.get("code") == "REFERENCE_PHASE_MISMATCH" and fault.get("side") in ("L","R"):
        side = "prawej" if fault["side"] == "R" else "lewej"
        return Notice(f"Sprawdź opóźnienia {side} strony",
                      f"Ustawienie nie odtwarza zmierzonej różnicy faz po {side} stronie. Dobór zwrotnicy jest wstrzymany.",
                      "system", True)
    if fault.get("code") == "REFERENCE_LEVEL_MISMATCH":
        role = fault["role"]
        return Notice("Sprawdź poziom dźwięku", f"{ROLE_LABELS.get(role, role)}. Poziom z pomiaru różni się od przewidywanego. Dobór wstrzymano. Sprawdź przypisanie i ustawienia.", "source", True)
    if status == "no_candidate":
        return Notice("Zachowaj obecne ustawienie", "Nie znaleziono wariantu dopuszczonego do próby.", "why")
    if status != "ok":
        if task in ("verify","standard","custom"):
            return Notice("Nie potwierdzono ustawienia", "Sprawdź przypisania pomiarów i dane odniesienia. Nie przygotowano plików do próby.", "system", True)
        return Notice("Nie można dokończyć zadania", "Sprawdź wybór i kompletność danych. Brak wyniku dla tego zadania.", "why", True)
    if task == "api_import" and r.get("session_report"):
        from rew_session_data import phase_explanation
        reason=phase_explanation(r["session_report"])
        if reason:
            return Notice("Nie potwierdzono zgodności z plikiem", reason, "why", True)
    if task == "verify":
        if not r.get("evidence"):
            return Notice("Brak potwierdzenia", "Brakuje danych z kontroli ustawienia.", "retry", True)
        return Notice("Potwierdzono zgodność ustawienia", "Zgodność dotyczy sprawdzonego zakresu. Opóźnienia wyjść pochodzą z wpisu z konsoli.", "design")
    if task in ("standard","custom"):
        return Notice("Wybierz wariant do próby", "To symulacja dla jednego miejsca. Przed oceną brzmienia potrzebna będzie weryfikacja pomiarowa.", "choose")
    if task == "check":
        checks = r.get("checks", {})
        rows = checks.get("sources", [])
        if not rows or any(not v.get("spl") for v in rows):
            return Notice("Sprawdź źródła pomiarów", "Brakuje danych do oceny co najmniej jednego źródła." if rows else "Brakuje pomiarów do sprawdzenia.", "why", True)
        from rew_session_data import phase_explanation
        blocked=[phase_explanation(v.get("session_report",{})) for v in rows]
        blocked=[b for b in blocked if b]
        if blocked:
            label="Nie potwierdzono zgodności z plikiem"
            if len(blocked)>1:
                label+=f" · liczba źródeł do sprawdzenia — {len(blocked)}"
            return Notice(label,blocked[0],"why",True)
        if any(v.get("phase_required",True) and not v.get("phase") for v in rows):
            return Notice("Możesz porównać poziomy", "Nie potwierdzono fazy dla wszystkich źródeł. Sama kontrola poziomu nie wystarcza do doboru.", "why", True)
        if checks.get("levels", {}).get("status") != "VERIFIED":
            return Notice("Sprawdź poziomy subwooferów", "Nie potwierdzono zmiany poziomu. Dobór wymaga uzupełnienia danych.", "levels", True)
        return Notice("Sprawdzono pomiary", "Sprawdź teraz zgodność ustawienia z pomiarem przed Dirac.", "verify")
    if task == "full_compare":
        post = r.get("post_dirac", {})
        decision = post.get("decision")
        msg = {"UZUPEŁNIJ_DANE_FAZY":"Sprawdź fazę i wspólny pomiar obu stron.",
               "UZUPEŁNIJ_POMIAR_CZASU":"Nie można ocenić wybrzmiewania. Sprawdź pomiary czasu.",
               "SPRAWDZ_SESJE":"Odniesienie czasu A i B jest niespójne. Sprawdź sesję.",
               "SPRAWDZ_USTAWIENIE_B":"Zachowaj A. Sprawdź pogorszenie w B.",
               "DO_ODSLUCHU_A_B":"Możesz przejść do odsłuchu. Wyrównaj głośność."}.get(decision, "Brak rozstrzygnięcia. Sprawdź zakres wyniku.")
        if post.get("time_requested") is False:
            msg += " Ocena czasu była wyłączona."
        return Notice("Porównanie po Dirac", msg, "listen" if decision=="DO_ODSLUCHU_A_B" else "why", decision!="DO_ODSLUCHU_A_B")
    if task == "compare":
        return Notice("Porównaj oba ustawienia w odsłuchu", "Porównano poziomy dźwięku w tym samym miejscu. Wyrównaj głośność przed odsłuchem.", "listen")
    if task == "time_compare":
        from rew_project_time import VERDICTS
        verdict = r.get("time_analysis", {}).get("verdict")
        return Notice("Czas wybrzmiewania", VERDICTS.get(verdict,"Nie rozstrzygnięto różnicy."), "why")
    if task == "export":
        return Notice("Przygotowano pliki do próby", "Zachowaj kopię ustawienia. Przeczytaj instrukcję przed użyciem plików.", "why")
    return Notice("Odczytano pomiary", "Sprawdź przypisanie każdego pomiaru.", "why")


def notes(project,r):
    return [n for n in project["listening"] if r.get("run_id") and n.get("run_id")==r["run_id"]
            and (n["a"],n["b"],n["stage"]) == (r.get("config_a"),r.get("config_b"),r.get("stage"))]


def ordinary(project,r,details=False):
    n = describe(r)
    lines = [n.title,n.reason]
    if r.get("task") in ("time_compare","full_compare") and r.get("status")=="ok":
        lines.insert(0,"Co zrobić teraz")
    if details and r.get("task") in ("import","api_import") and r.get("session_report"):
        from rew_session_data import report_text
        lines.append(report_text(r["session_report"]))
    fault = r.get("issue",{})
    if fault:
        lines.append("Źródło odniesienia przed Dirac — "+fault["source_name"])
        if details:
            lines += ["Sprawdź, czy obie strony opisano zgodnie z pomiarem i czy mikrofon był w tym samym miejscu.",
                      "Porównaj cztery wartości w „Mój system” z konsolą. Po poprawieniu danych ponownie sprawdź ustawienie."]
    if r.get("task") in ("verify","standard","custom"):
        c=active_config(project)
        if c:
            lines.append(f"Ustawienie odniesienia — {c['label']} · wersja {c['version']}")
    if r.get("task")=="check":
        names={s["id"]:s["name"] for s in project["sources"]}
        for row in r.get("checks",{}).get("sources",[]):
            state=source_state(row)
            lines.append(names.get(row["source_id"],"Źródło")+(" — "+state if state!=n.reason else ""))
        if r.get("checks"):
            lines.append("Zmiana poziomu subwooferów — "+("potwierdzona" if r["checks"].get("levels",{}).get("status")=="VERIFIED" else "brak potwierdzenia"))
    for c in r.get("candidates",[]):
        lines.append(c["label"]+(" — do próby" if c.get("safe") else " — niedopuszczony"))
    if r.get("config_a") and r.get("config_b"):
        cfg={c["key"]:f"{c['label']} · wersja {c['version']}" for c in project["configurations"]}
        lines += [k+" — "+cfg.get(r["config_"+k.lower()],"brak ustawienia") for k in ("A","B")]
        lines.append(r["stage"])
        post = r.get("post_dirac") or {}
        if post:
            lines.append(post["source_name"]+" · "+post["position"])
            if details:
                lines += [ROLE_LABELS.get(b["role"],b["role"])+" — "+b["original_name"] for b in post["bindings"]]
        elif r.get("rows"):
            lines += list(dict.fromkeys(row["position"]+" · "+ROLE_LABELS.get(row["role"],row["role"]) for row in r["rows"]))
        if r.get("time_analysis"):
            from rew_project_time import VERDICTS
            time=r["time_analysis"]
            lines.append("Powtarzalność odniesienia A sprawdzono w wybranym miejscu. Ocena dotyczy tylko tej serii.")
            if not post:
                lines += [time.get("source_name",""), time.get("position","")]
            for warning in time.get("warnings",[]):
                lines.append(warning.replace("wartości GD","wartości opóźnienia grupowego"))
            if r.get("task")=="time_compare":
                lines.append("Przed odsłuchem wyrównaj głośność." if time["verdict"] in ("POTENCJALNIE LEPSZY","BRAK POTWIERDZONEJ RÓŻNICY","ZMIANA BOCZNA / DO ODSŁUCHU") else "Zachowaj ustawienie A i sprawdź przyczynę.")
            if r.get("task")!="time_compare":
                lines.append(VERDICTS.get(time["verdict"],"Nie rozstrzygnięto różnicy."))
        for note in notes(project,r):
            lines.extend(["Twój odsłuch — "+note["choice"],"Głośność wyrównana." if note["level_matched"] else "Nie potwierdzono wyrównania głośności. Ogranicza to miarodajność porównania.",note["note"]])
    return "\n\n".join(lines)


def source_state(row):
    from rew_session_data import phase_explanation
    if row.get("spl") and (reason:=phase_explanation(row.get("session_report",{}))):
        return reason
    return ("Sprawdzono fazę i sumę" if row.get("phase") else
            "Dostępny poziom dźwięku. Nie potwierdzono fazy i sumy." if row.get("spl") else "Nie można odczytać danych.")


def diagnostic(project,r):
    lines=[ordinary(project,r,True)]
    f=r.get("issue")
    if f:
        lines += [f["code"]+" · "+f["role"], "Pasmo kontroli %g–%g Hz" % tuple(f["band_hz"])]
        for label,key in [("Mediana","median"),("90. percentyl (P90)","p90")]:
            lines.append(f"{label}  {f[key]} {f['unit']}   ·   limit {f[key+'_limit']} {f['unit']}")
        lines.append("P90 to wartość, której nie przekracza około 90% sprawdzanych błędów w tym paśmie.")
    lines.append("REWDO "+APP_VERSION+" · "+NAMES.get(r.get("task"),"Zadanie"))
    lines.append(json.dumps(r,ensure_ascii=False,indent=2))
    return "\n\n".join(lines)


def level_problem(message, fallback):
    """Przepuść zwykły opis braku bez liczb, kodów, jednostek i ścieżek."""
    if not isinstance(message,str) or not message.startswith(("Brak ", "Potwierdź ", "Wybierz ", "Pomiary ", "Sprawdź ")):
        return fallback
    import re
    if re.search(r"[^\s.,a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]|(?-i:[A-Z]{2})|mediana|percentyl|decybel|wynik techniczny", message, re.I):
        return fallback
    return message
