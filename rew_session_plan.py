"""Kontrola L/R/L+R. Wskazanie w REW nie jest jeszcze zapisem."""

from __future__ import annotations
from copy import deepcopy
from pathlib import Path
from rew_paths import io_path
import re
import rew_plan_profiles as profiles
from rew_app_metadata import APP_VERSION
from rew_project import uid, digest, utc_now
from rew_api_client import stable_uuid, attributes
from rew_mdat import infer_mdat_measurement_role

ROLES = {"L": "L sum", "R": "R sum", "L+R": "L+R"}
ORIGINS = ("Pomiar archiwalny", "Pomiar bieżący", "Kopia", "Obliczenie", "Nieustalone")
ACTIVE, PAUSED, PARTIAL, FINISHED = "W toku", "Pauza", "Zakończona częściowo", "Zakończona"


def config_hash(project, key):
    config = next((x for x in project["configurations"] if x["key"] == key), None)
    if not config:
        raise ValueError("Brak wybranej wersji konfiguracji w projekcie.")
    return digest({k: v for k, v in config.items() if k not in ("label", "created")})


def new_plan(
    project,
    path,
    key,
    stage,
    places,
    level,
    timing,
    system,
    *,
    mode=profiles.CONTROL,
    key_b="",
    n=3,
    stereo=False,
    bridge=False,
    design="P1",
):
    if mode == profiles.RAW:
        key = key_b = ""
        stage = "Bazowe"
    places = [p.strip() for p in places]
    if (
        len(places) not in (1, 3)
        or not all(places)
        or len(set(p.casefold() for p in places)) != len(places)
    ):
        raise ValueError("Podaj osobny, rozpoznawalny opis każdego miejsca mikrofonu.")
    if (mode != profiles.RAW and stage not in ("Przed Dirac", "Po Dirac")) or not all(
        x.strip() for x in (level, timing, system)
    ):
        raise ValueError("Wskaż etap i opisz wymagany tor, poziom oraz odniesienie czasowe.")
    steps = {}
    for i, mic in enumerate(places, 1):
        for ch, role in ROLES.items():
            code = f"P{i}/{ch}"
            steps[code] = dict(
                step_id=code,
                mic_id=f"P{i}",
                microphone=mic,
                channel=ch,
                role=role,
                repeat=1,
                total=1,
                pick=None,
                proof=None,
                issue="",
                deferred=False,
            )
    plan = dict(
        schema=1,
        app=APP_VERSION,
        plan_id=uid(),
        project_id=project["id"],
        project_path=str(io_path(path).resolve()),
        revision=0,
        created=utc_now(),
        template="MLP" if len(places) == 1 else "3POS",
        key=key,
        config_hash=config_hash(project, key) if mode == profiles.CONTROL else "",
        stage=stage,
        places=places,
        level=level.strip(),
        timing=timing.strip(),
        system=system.strip(),
        steps=steps,
        current="P1/L",
        state=ACTIVE,
        history=[],
        operation=None,
    )
    if mode != profiles.CONTROL:
        plan.update(schema=2, mode=mode, key_b=key_b, n=n, stereo=stereo, bridge=bridge, design=design)
        profiles.setup(plan, project, config_hash)
    event(plan, "Utworzono plan")
    return plan


def event(plan, action, code="", **data):
    plan["history"].append(dict(id=uid(), time=utc_now(), action=action, code=code, **data))


def saved(step):
    return bool(step["proof"] and not step["issue"])


def status(s):
    if s["issue"]:
        return "Do weryfikacji"
    if s["pick"]:
        return "Wymiana" if saved(s) else "Wskazano"
    if saved(s):
        return "Zapisano"
    return "Odłożony" if s["deferred"] else "Oczekuje"


def counts(p):
    rows = p["steps"].values()
    return sum(map(saved, rows)), len(rows), sum(bool(s["pick"]) for s in rows)


def summary(p):
    n, total, k = counts(p)
    missing = [s for s in p["steps"].values() if not saved(s)]
    prefix = ""
    if len(missing) == 1 and not k:
        s = missing[0]
        prefix = f"Pozycja {s['mic_id'][1:]}. " + (
            f"Sprawdź {profiles.step_label(s)}. "
            if s["issue"]
            else f"Brakuje pomiaru {profiles.step_label(s)}. "
        )
    return (
        prefix
        + f"Zapisano {n} z {total}."
        + (f" Czeka na zapis: {k}." if k else " Plan kompletny." if n == total else "")
    )


def group(p, code):
    if profiles.extended(p):
        return [s for s in p["steps"].values() if s["capture_id"] == p["steps"][code]["capture_id"]]
    return [s for s in p["steps"].values() if s["mic_id"] == p["steps"][code]["mic_id"]]


def advance(p, code, after_save=False):
    rows = list(p["steps"].values())
    block = group(p, code)
    others = [s for s in rows if s not in block]
    todo = [s for s in block if not saved(s) and not s["pick"] and not s["deferred"]]
    if not after_save:
        todo += [s for s in block if s["pick"]]
    todo += [s for s in others if not saved(s) and not s["deferred"]]
    todo += [s for s in rows if not saved(s) or s["pick"]]
    p["current"] = todo[0]["step_id"] if todo else code


def transition(p, state):
    if state not in (ACTIVE, PAUSED, PARTIAL, FINISHED):
        raise ValueError("Nieznany stan.")
    n, total, k = counts(p)
    if state in (PARTIAL, FINISHED) and (k or (state == FINISHED) != (n == total)):
        raise ValueError("Sprawdź braki. Najpierw zapisz lub cofnij wskazania.")
    p["state"] = state
    event(p, state, p["current"])


def role_hint(title):
    role = infer_mdat_measurement_role(title)
    if role in ("L main", "R main", "L sub", "R sub"):
        return role
    if role.startswith(("L+R", "L+P")):
        return "L+R"
    if role[:2] in ("L ", "R "):
        return role[0] + " sum"
    m = re.search(r"(?:^|[_\s-])(LR|L\+R|L|R)(?=$|[_\s-])", title.upper())
    if m:
        return ROLES.get(m[1], "L+R")
    return ""


def api_item(row, session):
    d = session.data
    return dict(
        kind="REW",
        title=row.title,
        date=row.date,
        uuid=stable_uuid(row),
        signature=digest(attributes(row)),
        session=d["session"],
        url=d["url"],
        version=d["version"],
        time=d["time"],
        hint=role_hint(row.title),
    )


def identities(item):
    keys = set()
    if item.get("uuid"):
        keys.add(("REW", item["uuid"]))
    if item.get("sha256"):
        keys.add((item["sha256"], item["position"]))
    return keys


def validate_unique(p):
    used = set()
    for s in p["steps"].values():
        for item in (s["proof"], s["pick"]):
            if not item:
                continue
            keys = identities(item)
            if not keys or keys & used:
                raise ValueError("Ten przebieg już przypisano. Wybierz inny pomiar.")
            used.update(keys)


def conflict(s, item):
    hint = item.get("hint")
    if hint and hint not in ("Nieprzypisany", s["role"]):
        return f"Opis wskazuje „{hint}”, a krok wymaga „{s['role']}”."
    return ""


def assign(p, code, item, origin, confirmed, reason="", ready=False):
    s = p["steps"][code]
    if p["state"] != ACTIVE:
        raise ValueError("Najpierw wznów plan.")
    if not confirmed or origin not in ORIGINS[:2]:
        raise ValueError("Potwierdź pochodzenie, warunki i niezależność rzeczywistego pomiaru.")
    if origin == ORIGINS[1] and not ready:
        raise ValueError("Potwierdź bieżącą pozycję, tor, kanał i gotowość.")
    if item["kind"] == "REW" and not item["uuid"]:
        raise ValueError("Niepewny UUID. Użyj ręcznego importu i sprawdź źródło.")
    profiles.item_guard(s, item)
    if conflict(s, item) and not reason.strip():
        raise ValueError(conflict(s, item) + " Wyjaśnij różnicę.")
    if item.get("bound") and item["bound"] != mapping(p, s):
        raise ValueError("Sprzeczność z potwierdzonym przypisaniem w projekcie.")
    if s["proof"] and s["proof"].get("source_id"):
        raise ValueError("Zapis przekazano do projektu. Oznacz błąd i popraw przypisanie w Pomiarach.")
    old = s["pick"]
    s["pick"] = dict(
        deepcopy(item), origin=origin, confirmed=utc_now(), ready=bool(ready), reason=reason.strip()
    )
    try:
        validate_unique(p)
    except ValueError:
        s["pick"] = old
        raise
    event(p, "Wskazano", code, item=s["pick"], previous=old)
    s["deferred"] = False
    advance(p, code)


def clear(p, code, defer=False):
    s = p["steps"][code]
    if p["state"] != ACTIVE:
        raise ValueError("Najpierw wznów plan.")
    event(p, "Odłożono" if defer else "Cofnięto wskazanie", code, previous=s["pick"])
    s.update(pick=None, deferred=defer and not saved(s))
    if defer:
        advance(p, code)


def reject(p, code, reason):
    s = p["steps"][code]
    if not reason.strip() or not s["proof"]:
        raise ValueError("Wskaż zapis i powód korekty.")
    event(p, "Oznaczono błędne", code, reason=reason, previous=s["proof"])
    s.update(proof=None, issue="", deferred=False)
    p["current"] = code
    p["state"] = ACTIVE


def mapping(p, s):
    return dict(
        role=s["role"],
        stage=s.get("stage", p["stage"]),
        microphone=s["microphone"],
        preset=s.get("preset", p["key"]),
    )


def verify_structure(p):
    if (
        p["schema"] not in (1, 2)
        or p["state"] not in (ACTIVE, PAUSED, PARTIAL, FINISHED)
        or (p["schema"] == 1 and p["stage"] not in ("Przed Dirac", "Po Dirac"))
    ):
        raise ValueError("Nieobsługiwana wersja lub stan planu.")
    places = p["places"]
    if (
        len(places) not in (1, 3)
        or len(set(x.strip().casefold() for x in places)) != len(places)
        or not all(x.strip() for x in places)
    ):
        raise ValueError("Nieprawidłowe pozycje.")
    if profiles.extended(p):
        profiles.validate(p)
    else:
        expected = [f"P{i}/{ch}" for i in range(1, len(places) + 1) for ch in ROLES]
        if list(p["steps"]) != expected or p["current"] not in expected:
            raise ValueError("Uszkodzona kolejka.")
        for code, s in p["steps"].items():
            mic, ch = code.split("/")
            if (
                s["step_id"],
                s["mic_id"],
                s["microphone"],
                s["channel"],
                s["role"],
                s["repeat"],
                s["total"],
            ) != (code, mic, places[int(mic[1:]) - 1], ch, ROLES[ch], 1, 1):
                raise ValueError("Niespójna definicja kroku.")
    for s in p["steps"].values():
        if s["proof"] and s["proof"]["trace_id"] != digest([s["proof"]["sha256"], s["proof"]["position"]]):
            raise ValueError("Niespójny identyfikator rekordu.")
    if p.get("operation"):
        op = p["operation"]
        if op["keys"] != [s["step_id"] for s in group(p, op["code"]) if s["pick"] or op.get("together")]:
            raise ValueError("Niespójny zakres zapisu.")
    validate_unique(p)


def report(p):
    def safe(x):
        return re.sub(r"([\\|*_\[\]\x60<>#])", r"\\\1", " ".join(str(x).split()))

    lines = [
        "# Plan sesji · " + profiles.title(p) + " · " + p["state"],
        "",
        summary(p),
        "",
        f"REWDO {p['app']} · {utc_now()} · {p['plan_id']} · rewizja {p['revision']}",
        "",
        f"Ustawienie {safe(p['key'] or 'RAW')}"
        + (f" · B {safe(p['key_b'])}" if p.get("key_b") else "")
        + f" · {p['stage']} · {safe(p['system'])} · poziom {safe(p['level'])} · odniesienie czasu {safe(p['timing'])}",
        "",
        "| Krok | Mikrofon | Stan | Przebieg | Źródło i rekord | Przekazano | Kontrola |",
        "|---|---|---|---|---|---|---|",
    ]
    for code, s in p["steps"].items():
        b = s["proof"] or {}
        a = s["pick"] or {}
        name = b.get("title", "") + ((" → " if b else "") + a["title"] if a else "")
        src = Path(b["path"]).name + f" / {b['position']}" if b else "—"
        lines.append(
            "| "
            + " | ".join(
                map(
                    safe,
                    [
                        code,
                        s["microphone"],
                        status(s),
                        name,
                        src,
                        "Tak" if b.get("source_id") else "Nie",
                        s["issue"] or b.get("quality", "—"),
                    ],
                )
            )
            + " |"
        )
    if profiles.raw(p):
        lines.extend(["", f"Pozycja projektowa {p['design']}. Pozostałe pozycje są kontrolne."])
    if profiles.split_message(p):
        lines.extend(["", profiles.split_message(p)])
    for i in range(len(p["places"])):
        rows = [s for s in p["steps"].values() if s["mic_id"] == f"P{i + 1}"]
        lines += [
            "",
            f"P{i + 1} · {sum(map(saved, rows))}/{len(rows)} · liczba plików {len({s['proof']['sha256'] for s in rows if saved(s)})}",
        ]
    lines += [
        "",
        "Kompletność planu nie potwierdza fazy ani przydatności do analizy czasu.",
        "",
        "## Historia decyzji (UTC)",
        "",
    ]
    for e in p["history"]:
        lines.append(
            "- "
            + safe(
                " ".join(
                    [
                        e["time"],
                        e["code"],
                        e["action"],
                        e.get("reason", ""),
                        e.get("item", {}).get("reason", ""),
                    ]
                )
            )
        )
    if profiles.raw(p):
        lines += ["", "## Potwierdzenia warunków", ""]
        for code, rows in profiles.blocks(p).items():
            for operation in dict.fromkeys(s["proof"]["operation"] for s in rows if s["proof"]):
                chosen = [s for s in rows if s["proof"] and s["proof"]["operation"] == operation]
                state = chosen[0]["proof"].get("conditions")
                if not state or any(s["issue"] for s in chosen):
                    lines.append(f"- {code} · niepotwierdzone lub wymagają sprawdzenia")
                elif chosen[0]["block"] == "RAW":
                    lines.append(
                        f"- {code} · MAIN {state['mainGainDb']:g} dB · SUB {state['subGainDb']:g} dB · deklaracja użytkownika"
                    )
                else:
                    lines.append(
                        f"- {code} · SUB {state['rawGainDb']:g} → {state['subGainDb']:g} dB · zgodność sesji potwierdzona"
                    )
    controls = {
        s["proof"]["operation"]: s["proof"]
        for s in p["steps"].values()
        if s["proof"] and s["proof"].get("control")
    }
    if controls:
        lines += ["", "## Kontrole odczytu REW", ""]
        for op, b in controls.items():
            lines.append(
                f"- REW {safe(b['decision']['version'])} · {op[:16]}/kontrola.md · SHA-256 {b['sha256']}"
            )
    return "\n".join(lines) + "\n"
