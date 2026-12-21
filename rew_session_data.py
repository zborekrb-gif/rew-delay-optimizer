"""Kontrole nowych migawek. Każda ocena ma własny zakres."""

from __future__ import annotations

import math
from pathlib import Path
from rew_paths import io_path
import tempfile

import numpy as np

from rew_api_client import (
    REWApiClient,
    REWApiMeasurement,
    REWApiError,
    decode_group_delay,
    decode_impulse_response,
    is_no_smoothing_label,
    read_snapshot,
    verify_measurement_state,
    verify_snapshot_response_integrity,
)
from rew_api_parity import compare_api_snapshot_to_mdat, parity_report_markdown, PhaseBlocked
from rew_app_metadata import APP_VERSION
from rew_project import atomic_json, sha256, utc_now


def check_time_record(record):
    """Availability and provenance, not a qualification of the decay."""
    status = {}
    for kind, field, info_field in (
        ("IR", "impulseResponse", "impulseInfo"),
        ("GD", "groupDelay", "groupDelayInfo"),
    ):
        raw = record.get(field)
        info = record.get(info_field)
        try:
            if field + "Error" in record:
                raise ValueError("błąd pobierania lub dekodowania")
            if not isinstance(raw, dict):
                raise ValueError("brak danych z REW")
            if not isinstance(info, dict):
                raise ValueError("brak metadanych")
            if kind == "IR":
                decoded = decode_impulse_response(raw)
                values = decoded["samples"]
                axis = decoded["time_s"]
                start = next(
                    (
                        raw[k]
                        for k in ("startTime", "startTimeSeconds", "startTimeSec", "startSeconds")
                        if k in raw
                    ),
                    None,
                )
                if start is None or not math.isfinite(float(start)) or isinstance(start, bool):
                    raise ValueError("brak początku osi czasu")
                if (
                    not np.any(values)
                    or info.get("normalisedRequested") is not False
                    or info.get("windowedRequested") is not False
                ):
                    raise ValueError("impuls zerowy lub niepewne okno albo normalizacja")
                if (
                    not math.isclose(
                        decoded["sample_rate_hz"] * decoded["sample_interval_s"], 1, rel_tol=1e-6
                    )
                    or not math.isclose(float(info.get("sampleRateHz", 0)), decoded["sample_rate_hz"])
                    or not math.isclose(
                        float(info.get("sampleIntervalSeconds", 0)), decoded["sample_interval_s"]
                    )
                    or not math.isclose(float(info.get("startTimeSeconds", math.nan)), axis[0], abs_tol=1e-10)
                    or not math.isclose(float(info.get("endTimeSeconds", math.nan)), axis[-1], abs_tol=1e-10)
                ):
                    raise ValueError("niespójna oś czasu")
                if any(raw[k] is not False for k in ("normalised", "normalized", "windowed") if k in raw):
                    raise ValueError("sprzeczna informacja o normalizacji lub oknie")
                if decoded["unit"].strip().casefold() not in (
                    "percent",
                    "%",
                    "pa",
                    "pascal",
                    "pascals",
                    "v",
                    "volt",
                    "volts",
                    "fs",
                ) or decoded["unit"] != info.get("unit"):
                    raise ValueError("brak potwierdzenia jednostki")
                if decoded["timing_reference"].strip().casefold() in (
                    "",
                    "none",
                    "unknown",
                    "no timing reference",
                ) or decoded["timing_reference"] != info.get("timingReference"):
                    raise ValueError("brak potwierdzenia odniesienia czasu")
                status["reference"] = decoded["timing_reference"]
            else:
                decoded = decode_group_delay(raw)
                values = decoded["group_delay_s"]
                axis = decoded["frequency_hz"]
                if info.get("unit") != "seconds" or str(
                    raw.get("unit", raw.get("units", "seconds"))
                ).lower() not in ("s", "sec", "second", "seconds"):
                    raise ValueError("niepotwierdzona jednostka GD")
                if not is_no_smoothing_label(decoded["smoothing"]) or not is_no_smoothing_label(
                    info.get("smoothingReturned")
                ):
                    raise ValueError("niepotwierdzony brak wygładzania")
                if not (
                    math.isclose(float(info.get("startFreqHz", 0)), axis[0])
                    and math.isclose(float(info.get("endFreqHz", 0)), axis[-1])
                ):
                    raise ValueError("niespójna oś częstotliwości")
            if (
                len(axis) < 2
                or len(axis) != len(values)
                or info.get("points") != len(values)
                or not np.isfinite(values).all()
                or not np.isfinite(axis).all()
                or not (np.diff(axis) > 0).all()
            ):
                raise ValueError("nieprawidłowe próbki lub oś")
            status[kind] = "Pobrano z REW"
        except (REWApiError, TypeError, ValueError, OverflowError, IndexError) as exc:
            status[kind] = "Nie potwierdzono — " + str(exc)
    return status


def raw_issue(payload, position=None, sub_gains=()):
    if "sessionMonitor" not in payload:
        return ""
    state = payload.get("measurementState")
    verified, missing = verify_measurement_state(state)
    if not verified or not str(state.get("microphone", "")).strip():
        return "Migawka diagnostyczna. Wczytaj ponownie z potwierdzeniem warunków RAW."
    if position is not None and position != state["microphone"]:
        return "Miejsce mikrofonu nie zgadza się z potwierdzeniem RAW."
    if any(
        v is not None and not math.isclose(float(v), float(state["subGainDb"]), abs_tol=1e-8)
        for v in sub_gains
    ):
        return "Poziom SUB w projekcie różni się od zapisu RAW."
    if (payload.get("parityCheck") or {}).get("status") in ("FAIL", "BLOCKED"):
        return "Nie potwierdzono zgodności z wybranym MDAT."
    return ""


def phase_explanation(report):
    """Przyczynę braku sum ustala kontrola pliku, nigdy jego nazwa."""
    parity = report.get("parity", {})
    if parity.get("status") != "BLOCKED":
        return ""
    if parity.get("phase") != "BLOCKED":
        return "Nie potwierdzono zgodności z plikiem. Nie używaj tego odczytu do oceny fazy."
    sides = frozenset(report.get("missing_sums", ()))
    scope = {frozenset(("L", "R")): "dla lewej i prawej strony",
             frozenset(("L",)): "dla lewej strony", frozenset(("R",)): "dla prawej strony"}.get(sides)
    if scope:
        return ("W pliku brakuje wspólnego pomiaru kolumny i subwoofera " + scope +
                ". Nie można potwierdzić fazy do doboru zwrotnicy.")
    return "Nie można jednoznacznie ustalić fazy w pliku. Nie używaj tego odczytu do doboru zwrotnicy."


def report_text(report):
    rows=report["traces"]
    result=report["parity"]
    n=len(rows)
    state={"PASS":"Sprawdzono zgodność w badanym zakresie.",
           "BLOCKED":phase_explanation(report),
           "FAIL":"Wykryto niezgodność. Nie dodano pomiarów.",
           "Nie zlecono":"Nie zlecono porównania z plikiem."}.get(result["status"],"Brak rozstrzygnięcia zgodności.")
    lines=["# Odczyt z REW", f"Liczba odczytanych pomiarów — {n}. "+state,
           "Warunki pomiarów bazowych — "+report["raw"]+"."]
    if result.get("mdatFile"):
        lines.append("Plik do porównania — "+Path(result["mdatFile"]).name)
    for k,label in (("IR","Odpowiedź impulsowa"),("GD","Opóźnienie grupowe")):
        missing=[row["name"] for row in rows if row[k]!="Pobrano z REW"]
        lines.append(f"{label} z REW — {n-len(missing)} z {n}.")
        if missing:
            lines.append("Brak odczytu dla pomiarów — "+", ".join(missing))
    if len({r.get("reference") for r in rows if r.get("reference")})>1:
        lines.append("Pomiary mają różne oznaczenia odniesienia czasu. Sprawdź wybór.")
    lines.append("Odczyt nie potwierdza wspólnego odniesienia czasu. Bez impulsu nie można ocenić wybrzmiewania.")
    return "\n\n".join(lines)


def technical_report_text(report):
    rows = report["traces"]
    result = report["parity"]
    n = len(rows)
    lines = [
        "# Odczyt REW",
        "",
        f"REWDO {report['app']} · REW {report['version']} · {report['created']}",
        "",
        f"SPL i faza z API — {report['frequency']}. Porównanie z MDAT — {result['status']}.",
        f"Warunki RAW — {report['raw']}.",
        "",
    ]
    for k in ("IR", "GD"):
        count = sum(r[k] == "Pobrano z REW" for r in rows)
        lines.append(f"{k} z potwierdzonymi danymi — {count} z {n}.")
    lines += [
        "",
        "Brak IR wyklucza ocenę energii późnej. GD wyznaczone z fazy jest oszacowaniem.",
        "Dostępność danych nie potwierdza wspólnego odniesienia czasu ani jakości zaniku.",
        "",
    ]
    if len({r.get("reference") for r in rows if r.get("reference")}) > 1:
        lines += ["Uwaga. Pomiary mają różne oznaczenia odniesienia czasu. Sprawdź wybór.", ""]
    for r in rows:
        lines += [
            f"{r['index']}. {r['name']}",
            "   IR — " + r["IR"],
            "   GD — " + r["GD"],
            "   Odniesienie — " + r.get("reference", "niepotwierdzone"),
            "",
        ]
    if "mdatFile" in result:
        lines += ["MDAT · " + result["mdatFile"]]
    if "reason" in result:
        lines += [result["reason"], ""]
    if "roles" in result:
        lines += [parity_report_markdown(result)]
    return "\n".join(lines)


def import_session(args, out, emit):
    out = io_path(out, reserve=80)
    client = REWApiClient(args["url"], timeout=12)
    version = args.get("version") or client.version()
    selected = [REWApiMeasurement(**m) for m in args["measurements"]]
    state = args.get("state") or {}
    if state and (not verify_measurement_state(state)[0] or not str(state.get("microphone", "")).strip()):
        raise ValueError("Brakuje potwierdzenia warunków RAW lub miejsca mikrofonu.")
    emit({"type": "stage", "message": "Sprawdzanie wyboru i pobieranie odpowiedzi REW…"})
    destination = out / "source.rewapi.json"
    if destination.exists():
        raise ValueError("W tym katalogu jest już migawka. Wybierz nowe miejsce.")
    with tempfile.TemporaryDirectory(dir=out, prefix="odczyt_") as folder:
        path = client.create_snapshot(
            selected,
            Path(folder) / destination.name,
            ppo=None,
            force_no_smoothing=True,
            include_group_delay=True,
            include_impulse=True,
            monitor_version=version,
            session_id=args.get("session_id", ""),
            measurement_state=state,
        )
        payload = read_snapshot(path)
        ok, problems = verify_snapshot_response_integrity(payload)
        if not ok:
            raise ValueError("Nie można potwierdzić SPL i fazy. " + " ".join(problems))
        rows = [
            dict(index=i, name=m.title, uuid=(rec["summary"].get("uuid") or ""), **check_time_record(rec))
            for i, (m, rec) in enumerate(zip(selected, payload["measurements"]), 1)
        ]
        if len(rows) != len(selected) or len(payload["measurements"]) != len(selected):
            raise ValueError("Liczba odczytanych pomiarów nie zgadza się z wyborem.")
        missing_sums = ()
        parity = {"status": "Nie zlecono"}
        if args.get("mdat"):
            emit({"type": "stage", "message": "Porównanie z wybranym MDAT…"})
            mdat = io_path(args["mdat"])
            checksum = sha256(mdat)
            try:
                parity = compare_api_snapshot_to_mdat(path, mdat, update_snapshot=False)
            except PhaseBlocked as exc:
                missing_sums = exc.missing_sums
                parity = {"status": "BLOCKED", "reason": str(exc), "phase": exc.status}
            except ValueError as exc:
                parity = {"status": "BLOCKED", "reason": str(exc)}
            if checksum != sha256(mdat):
                raise ValueError("Plik MDAT zmienił się podczas porównania.")
            parity.update(mdatFile=mdat.name, mdatSHA256=checksum)
            payload["parityCheck"] = parity
            if parity["status"] == "FAIL":
                payload["responseIntegrity"] = {
                    "status": "FAIL",
                    "problems": ["kontrola API–MDAT zakończona FAIL"],
                }
            atomic_json(path, payload)
        report = {
            "version": version,
            "session": args.get("session_id", ""),
            "app": APP_VERSION,
            "created": utc_now(),
            "traces": rows,
            "frequency": "PASS",
            "raw": "potwierdzone przez użytkownika" if state else "niepotwierdzone",
            "parity": parity,
            "sha256": sha256(path),
        }
        if missing_sums:
            report["missing_sums"] = list(missing_sums)
        atomic_json(out / "kontrola.json", report)
        (out / "kontrola.md").write_text(report_text(report), encoding="utf-8")
        if parity["status"] != "FAIL":
            path.rename(destination)
        return report
