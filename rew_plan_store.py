"""Lokalny dziennik planu, zweryfikowane odczyty i jawne przekazanie do projektu."""

from __future__ import annotations
from copy import deepcopy
from dataclasses import asdict
import rew_plan_profiles as profiles
import json
import os
from pathlib import Path
from rew_paths import io_path
import re
from rew_api_client import stable_uuid, attributes, read_snapshot
from rew_session_data import import_session, check_time_record
from rew_project import (
    atomic_json,
    user_dir,
    uid,
    utc_now,
    digest,
    sha256,
    changed,
    load_project,
    save_project,
    validate_project,
)
from rew_session_plan import (
    verify_structure,
    config_hash,
    saved,
    event,
    advance,
    group,
    validate_unique,
    role_hint,
    mapping,
    PAUSED,
    FINISHED,
    report,
)
from rew_workflow import import_source


def root(project_id):
    return io_path(user_dir() / "plany" / digest(project_id)[:20], reserve=142)


def discover(project_id):
    folder = root(project_id)
    current = list(folder.glob("*/plan.json"))
    by_id = {p.parent.name: p for p in current}
    for release in ("20_36_dev4", "20_36_dev3", "20_36_dev2", "20_36_dev1"):
        legacy = folder.parents[2] / release / "plany" / folder.name
        for path in legacy.glob("*/plan.json"):
            by_id.setdefault(path.parent.name, path)
    return sorted(by_id.values(), key=lambda x: x.stat().st_mtime_ns, reverse=True)


class Store:
    def __init__(self, project_id, plan_id):
        if not re.fullmatch("[a-f0-9]{32}", plan_id):
            raise ValueError("Niepoprawne ID planu.")
        self.project_id, self.plan_id = project_id, plan_id
        self.folder = root(project_id) / plan_id
        self.path = self.folder / "plan.json"
        self.last = None
        self.lock = None
        self.folder.mkdir(parents=True, exist_ok=True)
        for directory in (self.folder, self.folder.parent, self.folder.parent.parent):
            if directory.resolve() != directory.absolute():
                raise ValueError("Niedozwolony odsyłacz w katalogu planu.")
        handle = (self.folder / "plan.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise ValueError("Plan jest już otwarty w innym oknie.") from exc
        self.lock = handle

    def close(self):
        if self.lock:
            self.lock.close()
        self.lock = None

    def check(self, p):
        if not self.lock or p["project_id"] != self.project_id or p["plan_id"] != self.plan_id:
            raise ValueError("Nieprawidłowe powiązanie planu.")
        verify_structure(p)

    def decode(self, path):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            p = record["data"]
            if digest(p) != record["digest"]:
                raise ValueError("Suma kontrolna")
            self.check(p)
            return p
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            raise ValueError("Nie można odtworzyć planu. Sprawdź wersję i kopię zapasową.") from exc

    def load(self):
        p = self.decode(self.path)
        self.last = digest(p)
        return p

    def restore(self):
        p = self.decode(self.folder / "poprzedni.json")
        current = None
        if self.path.exists():
            try:
                current = json.loads(self.path.read_text("utf-8")).get("data", {}).get("schema")
            except (ValueError, TypeError, AttributeError):
                current = None
            if current is not None and current != p["schema"]:
                raise ValueError("Nie nadpisano obcej wersji planu.")
            self.path.rename(self.folder / ("uszkodzony-" + uid() + ".json"))
        self.last = None
        event(p, "Odtworzono poprzednią kopię")
        self.save(p)
        return p

    def save(self, p):
        self.check(p)
        if self.path.exists():
            previous = self.decode(self.path)
            if self.last != digest(previous) or previous["revision"] != p["revision"]:
                raise ValueError("Stan na dysku uległ zmianie. Otwórz plan ponownie.")
            atomic_json(self.folder / "poprzedni.json", dict(data=previous, digest=self.last))
        elif self.last is not None:
            raise ValueError("Plik planu zniknął. Wstrzymano zapis.")
        new = dict(p, revision=p["revision"] + 1, updated=utc_now())
        checksum = digest(new)
        atomic_json(self.path, dict(data=new, digest=checksum))
        self.last = checksum
        p.update(new)

    def write_report(self, p):
        self.check(p)
        path = self.folder / f"Kontrola_{p['template']}_r{p['revision']}_{uid()[:6]}.md"
        with path.open("x", encoding="utf-8") as f:
            f.write(report(p))
        return path


def checked_config(p, project):
    if (
        project["id"] != p["project_id"]
        or (not profiles.raw(p) and config_hash(project, p["key"]) != p["config_hash"])
        or (p.get("key_b") and config_hash(project, p["key_b"]) != p["hash_b"])
    ):
        raise ValueError("Projekt lub ustawienie uległo zmianie. Sprawdź wersję konfiguracji.")


def find_source(project, checksum):
    matches = [s for s in project["sources"] if s["sha256"] == checksum]
    if len(matches) > 1:
        raise ValueError("Kilka źródeł ma ten sam skrót. Sprawdź projekt.")
    return matches[0] if matches else None


def trace(source, proof):
    found = [
        t for t in source["traces"] if t["id"] == proof["trace_id"] and t["position"] == proof["position"]
    ]
    if len(found) != 1 or proof["trace_id"] != digest([source["sha256"], proof["position"]]):
        raise ValueError("Nie można ustalić rekordu źródłowego.")
    return found[0]


def mapped(source, t):
    return dict(
        preset=t["preset"] or source["configuration"],
        microphone=t["microphone"],
        stage=t["stage"],
        role=t["role"],
    )


def inspect_file(path, project):
    path = io_path(path).resolve()
    checksum = sha256(path)
    src = import_source(path)
    current = find_source(project, checksum)
    payload = read_snapshot(path) if path.suffix.lower() == ".json" else None
    if payload and payload.get("parityCheck", {}).get("status") == "FAIL":
        raise ValueError("FAIL kontroli API–MDAT. Zapis zablokowany.")
    rows = []
    for t in src["traces"]:
        pos = t["position"]
        item = dict(
            kind="Plik",
            title=t["name"],
            position=pos,
            trace_id=t["id"],
            path=str(path),
            sha256=checksum,
            uuid=None,
            date="",
            hint=role_hint(t["name"]),
            quality="MDAT · dostępne SPL. Sprawdź fazę oddzielnie.",
        )
        if payload:
            rec = payload["measurements"][pos - 1]
            profiles.inspect_snapshot(item, payload, rec)
            data = rec["summary"]
            state = payload.get("measurementState") or {}
            if state.get("userConfirmed"):
                item["recorded_mic"] = state.get("microphone", "")
                item["recorded_raw"] = state.get("raw") is True
            q = check_time_record(rec)
            item.update(
                date=data.get("date", ""),
                uuid=None
                if data.get("_rewdoSyntheticUUID")
                else str(data.get("uuid") or "").strip() or None,
                quality=f"SPL · IR {q['IR']} · GD {q['GD']} · API–MDAT {payload.get('parityCheck', {}).get('status', 'Nie zlecono')}",
            )
        if current and current["mapping_confirmed"]:
            existing = trace(current, item)
            if existing["role"] != "Nieprzypisany":
                item["bound"] = mapped(current, existing)
        rows.append(item)
    if src["sha256"] != checksum or sha256(path) != checksum:
        raise ValueError("Źródło zmieniło się podczas odczytu.")
    return src, rows


def start_capture(p, code, conditions=None, together=False):
    keys = [s["step_id"] for s in group(p, code) if s["pick"]]
    if together:
        if not profiles.extended(p):
            raise ValueError("Odczyt grupy dotyczy RAW lub A/B.")
        keys = []
        for s in group(p, code):
            b = s["proof"] or {}
            choice = s["pick"] or b.get("decision", {})
            if choice.get("kind") != "REW" or b.get("source_id"):
                raise ValueError(
                    "Do ponownego odczytu potrzebne są wszystkie wpisy w REW przed przekazaniem."
                )
            keys.append(s["step_id"])
    if p["state"] != "W toku" or not keys or p["operation"]:
        raise ValueError("Sprawdź stan planu i wybór.")
    p["operation"] = dict(
        id=uid(), code=code, keys=keys, conditions=deepcopy(conditions), together=together
    )
    event(p, "Rozpoczęto zapis", code, operation=p["operation"]["id"])


def capture(p, project, folder, rows, session, emit, cancelled, recover=False):
    """Pracuje na kopii. Jedynym miejscem zatwierdzenia jest Store.save w wątku GUI."""
    checked_config(p, project)
    op = p["operation"]
    if not re.fullmatch("[a-f0-9]{32}", op["id"]):
        raise ValueError("Niepoprawne ID zapisu.")
    steps = p["steps"]
    picks = {k: steps[k]["pick"] or steps[k]["proof"]["decision"] for k in op["keys"]}
    conditions = op.get("conditions")
    first = steps[op["keys"][0]]
    if conditions is not None:
        if first.get("block") not in ("RAW", "GAIN"):
            raise ValueError("Nie można przypisać warunków RAW do A/B.")
        profiles.check_state(first, conditions, project)
    if op.get("together") and any(a["kind"] != "REW" for a in picks.values()):
        raise ValueError("Wymagany jeden odczyt z REW.")
    live = {k: a for k, a in picks.items() if a["kind"] == "REW"}
    result = {}
    if live:
        out = folder / op["id"][:16]
        path = out / "source.rewapi.json"
        if out.resolve().parent != folder.resolve() or out.is_symlink():
            raise ValueError("Nieprawidłowy katalog odczytu.")
        if not recover:
            if not session or session.get("stale"):
                raise ValueError("Odśwież listę REW.")
            selected = []
            for item in live.values():
                matches = [x for x in rows if stable_uuid(x) == item["uuid"]]
                if (
                    len(matches) != 1
                    or digest(attributes(matches[0])) != item["signature"]
                    or any(item[k] != session[k] for k in ("url", "session", "version"))
                ):
                    raise ValueError("Lista lub sesja REW zmieniła się. Wskaż przebieg ponownie.")
                selected.append(asdict(matches[0]))
            out.mkdir()
            args = dict(
                url=session["url"],
                version=session["version"],
                session_id=session["session"],
                measurements=selected,
                state=conditions if first.get("block") == "RAW" else None,
            )
            control = import_session(args, out, emit)
        else:
            control = json.loads((out / "kontrola.json").read_text("utf-8"))
        if cancelled():
            raise ValueError("Anulowano odczyt.")
        source, items = inspect_file(path, project)
        if source["sha256"] != control["sha256"] or len(items) != len(live):
            raise ValueError("Niepełna lub zmieniona migawka.")
        for code, item in live.items():
            found = [r for r in items if r["uuid"] == item["uuid"]]
            if (
                len(found) != 1
                or item["session"] != control["session"]
                or item["version"] != control["version"]
            ):
                raise ValueError("Nie potwierdzono tożsamości zapisu.")
            result[code] = dict(found[0], control=str(out / "kontrola.json"))
    cache = {}
    for code, a in picks.items():
        if cancelled():
            raise ValueError("Zatrzymano.")
        if code not in live:
            path = a["path"]
            if path not in cache:
                cache[path] = inspect_file(path, project)[1]
            found = [
                r for r in cache[path] if r["trace_id"] == a["trace_id"] and r["sha256"] == a["sha256"]
            ]
            if len(found) != 1:
                raise ValueError("Plik lub jego rekord uległ zmianie.")
            result[code] = found[0]
        s = p["steps"][code]
        item = result[code]
        if item.get("bound") and item["bound"] != mapping(p, s):
            raise ValueError("Konflikt przypisania w projekcie.")
        profiles.item_guard(s, item)
        if not s["pick"] and s["proof"].get("conditions") != conditions:
            raise ValueError(f"{code} · inne warunki niż poprzednio. Wymień zapis jawnie.")
        if not s["pick"] and (
            not item.get("response_hash") or item["response_hash"] != s["proof"].get("response_hash")
        ):
            raise ValueError(f"{code} · dane odpowiedzi zmieniły się. Sprawdź przebieg i wymień go jawnie.")
        proof = dict(item, operation=op["id"], decision=a, conditions=deepcopy(conditions))
        event(p, "Zapisano", code, previous=s["proof"], proof=proof)
        s.update(proof=proof, pick=None, issue="", deferred=False)
    validate_unique(p)
    recheck(p, project)
    if any(steps[k]["issue"] and not steps[k]["issue"].startswith("Diagnostyka") for k in op["keys"]):
        raise ValueError("Nie można potwierdzić zapisu.")
    p["operation"] = None
    advance(p, op["code"], True)
    return p


def recheck(p, project):
    checked_config(p, project)
    cache = {}
    for code, s in p["steps"].items():
        b = s["proof"]
        if not b:
            continue
        reason = ""
        try:
            base = find_source(project, b["sha256"])
            profiles.check_source(p, s, base)
            if b.get("source_id"):
                if (
                    not base
                    or base["id"] != b["source_id"]
                    or not base["mapping_confirmed"]
                    or mapped(base, trace(base, b)) != mapping(p, s)
                ):
                    raise ValueError("Zmieniono lub odłączono przypisanie w projekcie.")
                b["path"] = base["path"]
            if b["path"] not in cache:
                cache[b["path"]] = sha256(b["path"])
            if cache[b["path"]] != b["sha256"]:
                raise ValueError("Plik ma inny skrót.")
            if base and base["mapping_confirmed"]:
                t = trace(base, b)
                if t["role"] != "Nieprzypisany" and mapped(base, t) != mapping(p, s):
                    raise ValueError("Sprzeczne przypisanie w projekcie.")
            reason = profiles.evidence_issue(s, b, project)
        except (ValueError, OSError) as exc:
            reason = str(exc)
        if reason != s["issue"]:
            event(p, "Sprawdzono źródło", code, reason=reason)
        s["issue"] = reason
        if reason and p["state"] == FINISHED:
            p["state"] = PAUSED
    return p


def prepare_transfer(p, project):
    """Bez zapisu na dysk i bez modyfikacji projektu wywołującego."""
    recheck(p, project)
    profiles.check_transfer(p, project)
    if any(s["issue"] or s["pick"] for s in profiles.eligible(p)):
        raise ValueError("Rozwiąż konflikty i zapisz wskazania przed przekazaniem.")
    updated = deepcopy(project)
    sources = {}
    preview = []
    for s in profiles.eligible(p):
        code = s["step_id"]
        if not saved(s):
            continue
        b = s["proof"]
        checksum = b["sha256"]
        if checksum not in sources:
            src = find_source(updated, checksum)
            if not src:
                src = inspect_file(b["path"], updated)[0]
                if src["sha256"] != checksum:
                    raise ValueError("Plik zmienił zawartość.")
                for t in src["traces"]:
                    t["role"] = "Nieprzypisany"
                updated["sources"].append(src)
            elif sha256(src["path"]) != checksum:
                raise ValueError("Wskaż oryginał pliku w Pomiarach.")
            profiles.check_source(p, s, src)
            sources[checksum] = src
        src = sources[checksum]
        t = trace(src, b)
        target = mapping(p, s)
        if not src["mapping_confirmed"] and any(
            x["role"] != "Nieprzypisany"
            and not any(saved(z) and z["proof"]["trace_id"] == x["id"] for z in p["steps"].values())
            for x in src["traces"]
        ):
            raise ValueError("Pozostałe role w pliku wymagają sprawdzenia w Pomiarach.")
        if mapped(src, t) != target:
            if src["mapping_confirmed"] and t["role"] != "Nieprzypisany":
                raise ValueError("Nie można nadpisać potwierdzonego przypisania.")
            t.update(target)
        b["source_id"] = src["id"]
        reused = " · istniejące źródło" if find_source(project, checksum) else ""
        preview.append(
            f"{code}{reused} · {s['microphone']} · {src['name']} #{b['position']} · {t['name']} → {s['role']}"
        )
    if not sources:
        raise ValueError("Najpierw zapisz przebiegi.")
    for src in sources.values():
        members = [s for s in profiles.eligible(p) if saved(s) and s["proof"]["sha256"] == src["sha256"]]
        profiles.finish_source(p, src, members)
        src["mapping_confirmed"] = True
        if not profiles.extended(p) and all(
            t["role"] != "Nieprzypisany" and t["stage"] == p["stage"] for t in src["traces"]
        ):
            src["stage"] = p["stage"]
    if updated != project:
        changed(updated)
    validate_project(updated)
    return updated, preview


def commit_project(path, original, updated):
    if digest(load_project(path)) != digest(original):
        raise ValueError("Projekt zmieniono na dysku. Otwórz go ponownie.")
    warning = ""
    if updated != original:
        try:
            save_project(path, updated)
        except (OSError, ValueError) as exc:
            if digest(load_project(path)) != digest(updated):
                raise
            warning = "Zapisano projekt. Nie zapisano preferencji. " + str(exc)
        if digest(load_project(path)) != digest(updated):
            raise ValueError("Sprawdź zapis projektu na dysku.")
    return warning
