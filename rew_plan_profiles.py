"""Definicje bloków etapu 2B. Bez odczytów urządzeń i bez uprawnień wynikających z liczników."""

from __future__ import annotations
from copy import deepcopy
import math
from pathlib import Path
from rew_project import number, digest
from rew_api_client import verify_measurement_state
from rew_session_data import raw_issue

CONTROL = "Kontrola L, R, L+R"
RAW = "RAW"
AB = "A/B po Dirac"
TIME = "A/B do oceny czasu"
MODES = (CONTROL, RAW, AB, TIME)
SUMS = ("L sum", "R sum", "L+R")
BRIDGE = "Zmiana poziomu"


def extended(p):
    return p.get("schema") == 2


def raw(p):
    return extended(p) and p["mode"] == RAW


def title(p):
    return f"{p['mode']} · {p['template']}" if extended(p) else p["template"]


def build(p):
    mode = p["mode"]
    if mode not in MODES[1:]:
        raise ValueError("Nieobsługiwany rodzaj planu.")
    is_raw = mode == RAW
    if is_raw:
        if p["stage"] != "Bazowe" or p["key"] or p["key_b"]:
            raise ValueError("RAW wymaga etapu Bazowe bez fikcyjnego presetu.")
        if type(p["n"]) is not int or p["n"] not in (2, 3):
            raise ValueError("Wybierz po 2 lub 3 pomiary SUM na stronę.")
        if p["design"] not in [f"P{i + 1}" for i in range(len(p["places"]))]:
            raise ValueError("Wskaż pozycję RAW do projektowania.")
        if type(p["bridge"]) is not bool or type(p["stereo"]) is not bool:
            raise ValueError("Sprawdź opcje RAW.")
    else:
        if p["stage"] not in (("Po Dirac",) if mode == AB else ("Przed Dirac", "Po Dirac")):
            raise ValueError(
                "Porównanie A/B wymaga etapu Po Dirac. Ocenę czasu można też zaplanować przed Dirac."
            )
        if not p["key"] or not p["key_b"] or p["key"] == p["key_b"]:
            raise ValueError("Wybierz dwa różne ustawienia A i B.")
    steps = {}

    def add(block, role, repeat=1, total=1):
        key = p["key_b"] if block == "B" else p["key"]
        stage = BRIDGE if block == "GAIN" else p["stage"]
        capture_id = mic_id + ("/" + block if is_raw else "/AB")
        code = f"{mic_id}/{block}/{role}" + (f"/{repeat}" if total > 1 else "")
        steps[code] = dict(
            step_id=code,
            mic_id=mic_id,
            microphone=mic,
            channel=role.split()[0],
            role=role,
            block=block,
            stage=stage,
            preset=key,
            capture_id=capture_id,
            repeat=repeat,
            total=total,
        )

    for i, mic in enumerate(p["places"], 1):
        mic_id = f"P{i}"
        if is_raw:
            for ch in ("L", "R"):
                add("RAW", ch + " main")
                add("RAW", ch + " sub")
                for j in range(p["n"]):
                    add("RAW", ch + " sum", j + 1, p["n"])
            if p["stereo"]:
                for j in range(3):
                    add("RAW", "L+R", j + 1, 3)
            if p["bridge"] and mic_id == p["design"]:
                for role in SUMS[:2]:
                    add("GAIN", role)
        else:
            for block, count in (("A", 3 if mode == TIME else 1), ("B", 1)):
                for j in range(count):
                    for role in SUMS:
                        add(block, role, j + 1, count)
    return steps


def setup(p, project, config_hash):
    steps = build(p)
    p["config_hash"] = config_hash(project, p["key"]) if p["key"] else ""
    p["hash_b"] = config_hash(project, p["key_b"]) if p["key_b"] else ""
    p["steps"] = {k: dict(s, pick=None, proof=None, issue="", deferred=False) for k, s in steps.items()}
    p["current"] = next(iter(steps))
    p["definition"] = definition(p)


def definition(p):
    keys = (
        "mode",
        "template",
        "places",
        "key",
        "key_b",
        "config_hash",
        "hash_b",
        "stage",
        "system",
        "timing",
        "level",
        "design",
        "bridge",
        "n",
        "stereo",
    )
    return digest([p[k] for k in keys])


def validate(p):
    expected = build(p)
    if (
        p["definition"] != definition(p)
        or list(expected) != list(p["steps"])
        or p["current"] not in expected
        or any(
            any(p["steps"][k][field] != val for field, val in row.items()) for k, row in expected.items()
        )
    ):
        raise ValueError("Zmieniono definicję lub kolejność wymagań planu.")
    for s in p["steps"].values():
        if s["proof"] and not s["proof"]["decision"].get("confirmed"):
            raise ValueError("Brak decyzji przypisania.")


def blocks(p):
    result = {}
    for s in p["steps"].values():
        result.setdefault(s["capture_id"], []).append(s)
    return result


def step_label(s):
    if "block" not in s:
        return s["channel"]
    label = "Drugi poziom" if s["block"] == "GAIN" else s["block"]
    return f"{label} · {s['role']} · {s['repeat']}/{s['total']}"


def level_for(project, kind):
    values = project["gains"][kind]
    label = "RAW" if kind == "raw" else "odsłuchu"
    vals = [number(values.get(side), f"SUB {label} {side}", low=-60, high=12) for side in ("L", "R")]
    if abs(vals[0] - vals[1]) > 1e-9:
        raise ValueError(f"Różne poziomy SUB L/R dla {label}. Sprawdź Mój system.")
    if not values["origin"].strip():
        raise ValueError(f"Podaj w Mój system źródło poziomu {label}.")
    return vals[0]


def check_state(s, state, project):
    """Potwierdzenie dotyczy konkretnego miejsca i grupy zapisu."""
    if not isinstance(state, dict) or state.get("microphone") != s["microphone"]:
        raise ValueError("Brak potwierdzenia miejsca mikrofonu lub niezgodna pozycja.")
    if s["block"] == "RAW":
        verified, missing = verify_measurement_state(state)
        if not verified:
            raise ValueError("Niepełne warunki RAW. Sprawdź " + ", ".join(missing))
        if not all(
            type(state[k]) in (int, float) and math.isfinite(state[k]) for k in ("mainGainDb", "subGainDb")
        ):
            raise ValueError("Wpisz rzeczywiste, skończone poziomy MAIN i SUB.")
        if not math.isclose(state["subGainDb"], level_for(project, "raw"), rel_tol=0, abs_tol=1e-8):
            raise ValueError("Poziom SUB różni się od RAW w projekcie.")
    elif s["block"] == "GAIN":
        if state.get("same_session") is not True:
            raise ValueError("Potwierdź zgodność sesji przy drugim poziomie.")
        start = level_for(project, "raw")
        end = level_for(project, "listening")
        if not 0 < end - start <= 12:
            raise ValueError("Kontrola wymaga wzrostu SUB powyżej 0 do 12 dB.")
        if (state.get("rawGainDb"), state.get("subGainDb")) != (start, end):
            raise ValueError("Zmieniono poziomy w projekcie.")
    return state


def bridge_state(step, project, confirmed):
    return check_state(
        step,
        dict(
            microphone=step["microphone"],
            same_session=confirmed,
            rawGainDb=level_for(project, "raw"),
            subGainDb=level_for(project, "listening"),
        ),
        project,
    )


def item_guard(step, item):
    if item.get("recorded_mic") and item["recorded_mic"] != step["microphone"]:
        raise ValueError("Miejsce w migawce nie odpowiada krokowi.")
    if item.get("recorded_raw") and step.get("block") != "RAW":
        raise ValueError("Migawka RAW nie pasuje do tego bloku.")


def evidence_issue(step, b, project):
    if step.get("block") not in ("RAW", "GAIN"):
        return ""
    try:
        state = check_state(step, b.get("conditions"), project)
        if step["block"] == "RAW" and Path(b["path"]).suffix.lower() == ".json":
            recorded = check_state(step, b.get("recorded_state"), project)
            if any(state[k] != recorded[k] for k in ("mainGainDb", "subGainDb")):
                raise ValueError("Poziomy nie odpowiadają migawce.")
            if b.get("raw_error"):
                raise ValueError(b["raw_error"])
    except (ValueError, TypeError, KeyError) as exc:
        return "Diagnostyka · " + str(exc)
    return ""


def inspect_snapshot(item, payload, record):
    state = payload.get("measurementState") or {}
    if state:
        item["recorded_state"] = deepcopy(state)
    if state.get("raw"):
        item["raw_error"] = raw_issue(dict(payload, sessionMonitor=payload.get("sessionMonitor", {})))
    item["response_hash"] = digest(
        [record.get(k) for k in ("frequencyResponse", "impulseResponse", "groupDelay")]
    )


def eligible(p):
    """Zestaw przeznaczony do przekazania. Materiał kontrolny z bocznych RAW zostaje w planie."""
    if not extended(p):
        return list(p["steps"].values())
    return [s for s in p["steps"].values() if not raw(p) or s["mic_id"] == p["design"]]


def check_transfer(p, project):
    if not extended(p):
        return
    used = {}
    for group, rows in blocks(p).items():
        if raw(p) and rows[0]["mic_id"] != p["design"]:
            continue
        for s in rows:
            if s["issue"] or s["pick"] or not s["proof"]:
                raise ValueError(
                    f"{s['step_id']} · brak poprawnego zapisu. Nie przekazano niepełnego bloku."
                )
        ids = {s["proof"]["sha256"] for s in rows}
        if len(ids) != 1:
            raise ValueError(
                group + " · zapisy są w kilku plikach. Pobierz całą grupę razem lub wskaż jedno źródło."
            )
        checksum = next(iter(ids))
        if checksum in used:
            raise ValueError("Różne pozycje lub poziomy wymagają oddzielnych źródeł.")
        used[checksum] = group
        if p["mode"] == TIME and Path(rows[0]["proof"]["path"]).suffix.lower() != ".json":
            raise ValueError("Do oceny czasu wymagana jest wspólna migawka API z impulsem dla A i B.")
        if raw(p):
            conditions = {digest(s["proof"].get("conditions")) for s in rows}
            if len(conditions) != 1:
                raise ValueError("W jednej grupie zapisano różne potwierdzenia. Zweryfikuj całą grupę.")
            for s in rows:
                issue = evidence_issue(s, s["proof"], project)
                if issue:
                    raise ValueError(issue)
            stage = rows[0]["stage"]
            if any(x["stage"] == stage and x["sha256"] != checksum for x in project["sources"]):
                raise ValueError(
                    f"Projekt zawiera już inny plik dla etapu {stage}. Sprawdź źródła w Pomiarach."
                )
    if raw(p) and not p["bridge"] and any(x["stage"] == BRIDGE for x in project["sources"]):
        raise ValueError(
            "W projekcie jest już zmiana poziomu. Sprawdź zgodność obu źródeł w osobnym planie RAW ze zmianą poziomu."
        )


def check_source(p, s, src):
    if not src:
        return
    stage = s.get("stage", p["stage"])
    key = s.get("preset", p["key"])
    if (
        src["stage"] not in ("Nieustalony", stage)
        or src.get("raw_confirmed")
        and stage != "Bazowe"
        or src.get("configuration") not in ("", key)
    ):
        raise ValueError("Inny etap lub ustawienie źródła w projekcie.")
    if extended(p) and s["proof"].get("source_id") and src["stage"] != stage:
        raise ValueError("Zmieniono etap przekazanego źródła.")
    if raw(p):
        gain = "raw" if stage == "Bazowe" else "listening"
        if src.get("gain_state") not in ("", gain):
            raise ValueError("Inny poziom źródła w projekcie.")
        if s["proof"].get("source_id") and (
            src.get("gain_state") != gain
            or src["stage"] != stage
            or not src.get("raw_confirmed" if gain == "raw" else "session_confirmed")
            or gain == "raw"
            and not src.get("timing_confirmed")
            or p["bridge"]
            and not src.get("session_confirmed")
        ):
            raise ValueError("Wycofano warunki RAW lub zmiany poziomu.")


def finish_source(p, src, rows):
    if not extended(p):
        return
    assigned = {x["proof"]["trace_id"] for x in rows}
    if any(t["id"] not in assigned and t["role"] != "Nieprzypisany" for t in src["traces"]):
        raise ValueError("W pliku są inne aktywne przypisania. Sprawdź je w Pomiarach.")
    if raw(p):
        stage = rows[0]["stage"]
        is_raw = stage == "Bazowe"
        src.update(stage=stage, gain_state="raw" if is_raw else "listening")
        if is_raw:
            src.update(raw_confirmed=True, timing_confirmed=True)
            if p["bridge"]:
                src["session_confirmed"] = True
        else:
            src.update(session_confirmed=True)
    else:
        src["stage"] = p["stage"]


def split_message(p):
    if not extended(p):
        return ""
    split = [
        g for g, rows in blocks(p).items() if len({s["proof"]["sha256"] for s in rows if s["proof"]}) > 1
    ]
    return (
        "Podzielone źródła: "
        + ", ".join(split)
        + ". Do analizy potrzebny jest wspólny odczyt każdej grupy."
        if split
        else ""
    )
