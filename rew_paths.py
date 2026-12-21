"""Ścieżki operacji plikowych. Bez modyfikacji rejestru i ustawień Windows."""

from __future__ import annotations

import ntpath
import os
from pathlib import Path, PureWindowsPath


def windows_path(absolute: str, reserve: int = 0) -> str:
    """Reserve counts UTF-16 units for names created below the directory."""
    if absolute.startswith(("\\\\?\\", "\\\\.\\")):
        return absolute
    if len(absolute.encode("utf-16-le", "surrogatepass")) // 2 + reserve < 248:
        return absolute
    name = ntpath.normpath(absolute)
    path = PureWindowsPath(name)
    if not path.is_absolute():
        raise ValueError("Długa ścieżka wymaga pełnej nazwy dysku albo udziału.")
    # Extended-length paths bypass ordinary Win32 normalization. Never reinterpret
    # a device or a component that Windows would otherwise trim.
    for part in path.parts[1:]:
        if part.endswith((" ", ".")) or ":" in part or PureWindowsPath(part).is_reserved():
            raise ValueError("Niejednoznaczna nazwa w długiej ścieżce Windows.")
    if name.startswith("\\\\"):
        return "\\\\?\\UNC\\" + name[2:]
    return "\\\\?\\" + name


def io_path(value, reserve: int = 0) -> Path:
    path = Path(value)
    if os.name != "nt":
        return path
    absolute = os.path.abspath(path)
    native = windows_path(absolute, reserve)
    return Path(native) if native != absolute or absolute.startswith("\\\\?\\") else path


def worker_cwd(folder):
    """CreateProcess has a separate limit for its current working directory."""
    if os.name == "nt" and str(folder).startswith("\\\\?\\"):
        return None  # All job paths are absolute. Inherit the working directory.
    return folder
