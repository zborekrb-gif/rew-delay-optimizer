"""Stan odczytu REW. Zmiany listy nie są dowodem wykonania pomiaru."""

from __future__ import annotations

import copy
import json
from rew_paths import io_path
import threading
import queue
from datetime import datetime

from rew_api_client import REWApiClient, REW_EMPTY_MAP_VERSION, attributes, normalise_api_url, stable_uuid
from rew_project import atomic_json, digest, sha256, uid, user_dir, utc_now


BASE_VERSION = REW_EMPTY_MAP_VERSION


def session_path(project_id, url):
    return user_dir() / "sesje" / (digest([project_id, normalise_api_url(url)]) + ".json")


def describe(row):
    return {
        "uuid": stable_uuid(row),
        "title": row.title,
        "signature": digest(attributes(row)),
        "duplicate": row.duplicate_uuid,
        "reported": row.uuid if row.duplicate_uuid else None,
    }


def session_diff(old, rows, version, now):
    """Pure transition. Incomplete reads never enter this function."""
    data = copy.deepcopy(old)
    baseline = data["rows"] is None
    current = [describe(row) for row in rows]
    active = {r["uuid"]: r for r in current if r["uuid"]}
    repeated = {r["reported"] for r in current if r["duplicate"]}
    labels = []
    events = []
    known = data["known"]
    for row in current:
        key = row["uuid"]
        if not key:
            if row["reported"] and row["reported"] not in known:
                known[row["reported"]] = dict(
                    row, status="conflict", label="Sprawdź przypisanie", added=False
                )
            labels.append("Sprawdź przypisanie")
            continue
        previous = known.get(key)
        if previous is None:
            label = "Stan początkowy" if baseline else "Nowy w REW"
        elif previous["status"] in ("conflict", "review"):
            label = "Sprawdź przypisanie"
        elif previous["status"] == "removed":
            label = "Powrócił"
        elif previous["signature"] != row["signature"]:
            label = "Zmieniony opis"
        else:
            label = previous["label"]
        state = "review" if label == "Sprawdź przypisanie" else "present"
        item = dict(row, status=state, label=label, added=previous["added"] if previous else not baseline)
        if item != previous and not baseline:
            events.append([label, key, row["title"]])
        known[key] = item
        labels.append(label)
    missing = []
    for key, record in known.items():
        if key in active:
            continue
        if key in repeated:
            if record["status"] != "conflict":
                events.append(["Powtórzony UUID", key, record["title"]])
            record["status"] = "conflict"
            continue
        if record["status"] == "removed":
            continue
        if record["status"] == "pending" and not old.get("stale"):
            record["status"] = "removed"
            events.append(["Usunięty z listy", key, record["title"]])
        else:
            record["status"] = "pending"
            missing.append(record["title"])
    different = (
        data["rows"] != current
        or data["version"] != version
        or bool(data.get("stale"))
        or data["known"] != old["known"]
    )
    data.update(rows=current, version=version, stale="", time=now)
    if baseline:
        events.append(["Stan początkowy", "", str(len(rows))])
    if different and (
        events or data["rows"] != old["rows"] or data["version"] != old["version"] or old.get("stale")
    ):
        data["history"].append(
            {
                "time": now,
                "version": version,
                "events": events,
                "order": [r["uuid"] or r["signature"] for r in current],
            }
        )
    return data, labels, missing, different


class Session:
    def __init__(self, project_id, url, path=None):
        self.path = io_path(path) if path else session_path(project_id, url)
        self.data = {
            "schema": 1,
            "project": project_id,
            "url": normalise_api_url(url),
            "session": uid(),
            "created": utc_now(),
            "time": "",
            "version": "",
            "stale": "",
            "rows": None,
            "known": {},
            "history": [],
            "imports": [],
        }
        self.last_digest = None
        self.warnings = []
        if self.path.exists():
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
                data = payload["data"]
                if (
                    payload["digest"] != digest(data)
                    or any(data[k] != self.data[k] for k in ("project", "url", "schema"))
                    or not all(isinstance(data[k], type(v)) for k, v in self.data.items() if k != "rows")
                    or not isinstance(data["rows"], list)
                ):
                    raise ValueError()
                self.data = data
                self.last_digest = payload["digest"]
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"Nie można odtworzyć sesji. Zachowano plik {self.path}. "
                    "Sprawdź kopię lub wybierz nową sesję."
                ) from exc

    def verify_imports(self, project_sources):
        self.warnings = []
        for record in self.data["imports"]:
            key = record["source_id"]
            source = project_sources.get(key)
            try:
                if (
                    not source
                    or source["sha256"] != record["sha256"]
                    or sha256(source["path"]) != record["sha256"]
                ):
                    raise ValueError()
            except (OSError, KeyError, TypeError, ValueError):
                self.warnings.append(
                    "Brak lub zmiana migawki z " + record["time"] + ". Sprawdź źródło w projekcie."
                )

    def save(self, data):
        if self.path.exists() or self.last_digest is not None:
            try:
                previous = json.loads(self.path.read_text(encoding="utf-8"))
                if (
                    not self.last_digest
                    or digest(previous["data"]) != self.last_digest
                    or previous["digest"] != self.last_digest
                ):
                    raise ValueError()
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise ValueError("Stan sesji na dysku zmienił się. Zamknij okno i sprawdź zapis.") from exc
        identity = digest(data)
        atomic_json(self.path, {"data": data, "digest": identity})
        self.data, self.last_digest = data, identity

    def accept(self, rows, version):
        new, labels, missing, modified = session_diff(self.data, rows, version, utc_now())
        if modified:
            self.save(new)
        else:
            self.data = new
        return labels, missing

    def stale(self, reason):
        if self.data["rows"] is not None and reason != self.data["stale"]:
            event = {"time": utc_now(), "error": reason}
            self.save(dict(self.data, stale=reason, history=self.data["history"] + [event]))

    def imported(self, source, report):
        record = {
            "source_id": source["id"],
            "sha256": source["sha256"],
            "path": source["path"],
            "traces": [r["id"] for r in source["traces"]],
            "time": utc_now(),
            "report": report,
        }
        self.save(dict(self.data, imports=self.data["imports"] + [record]))

    def summary(self):
        rows = self.data["rows"] or []
        known = self.data["known"]
        new = sum(r["added"] and r["status"] == "present" for r in known.values())
        removed = sum(r["status"] == "removed" for r in known.values())
        review = sum(not r["uuid"] or known[r["uuid"]]["status"] == "review" for r in rows)
        result = (
            f"Pomiary w REW · {len(rows)}     Nowe na liście · {new}"
            if rows
            else "Połączono. W REW nie ma pomiarów."
        )
        if removed:
            result += f"     Usunięte z listy · {removed}"
        if review:
            result += f"     Do sprawdzenia · {review}"
        return result

    def last_time(self):
        stamp = self.data.get("time")
        return datetime.fromisoformat(stamp).astimezone().strftime("%H:%M:%S") if stamp else "—"


class Reader:
    """One outstanding request, even across a close and immediate reopen."""

    def __init__(self):
        self.worker = None
        self.cancelled = threading.Event()
        self.replies = queue.Queue()
        self.generation = 0

    @property
    def busy(self):
        return self.worker is not None and self.worker.is_alive()

    def cancel(self):
        self.generation += 1
        self.cancelled.set()

    def start(self, project_id, url, project_sources, session=None, reconnect=True):
        if self.busy:
            return False
        self.cancel()
        self.cancelled = threading.Event()
        self.worker = threading.Thread(
            target=self._read,
            args=(self.generation, self.cancelled, project_id, url, project_sources, session, reconnect),
            daemon=True,
        )
        self.worker.start()
        return True

    def _read(self, token, stop, project_id, url, sources, session, reconnect):
        try:
            client = REWApiClient(url, timeout=3)
            if session is None:
                session = Session(project_id, url)
            version = session.data["version"]
            connecting = reconnect or not version
            if connecting:
                session.verify_imports(sources)
                version = client.version()
                if version != (session.data["version"] or BASE_VERSION):
                    client.check_paths()
            if stop.is_set():
                return
            # Przy nagłym opróżnieniu potwierdź wersję serwera przed
            # uznaniem {}. Pusta sesja w zwykłym cyklu wymaga tylko listy.
            pending = any(item["status"] == "pending" for item in session.data["known"].values())
            check_empty = not connecting and (session.data["rows"] or pending)
            rows = client.read_list(stop, confirmed_version=None if check_empty else version).checked()
            result = (session, version, rows, None)
        except Exception as exc:
            result = (session, "", None, exc)
        if not stop.is_set():
            self.replies.put((token, result))

    def result(self):
        while True:
            try:
                token, result = self.replies.get_nowait()
            except queue.Empty:
                return None
            if token == self.generation:
                return result
