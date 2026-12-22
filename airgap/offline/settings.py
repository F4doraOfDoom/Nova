"""Per-user nonsecret preferences. No config in the working directory or beside the ZIP."""

from __future__ import annotations

import ctypes
import json
import os
import tempfile
from pathlib import Path

from . import UserError
from .policy import Settings, parse


def local_drive(path):
    p = Path(path)
    if not p.is_absolute() or str(p).startswith(("\\", "//")):
        raise UserError("Choose a file on this PC.")
    if os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(p.anchor) not in (2, 3, 5, 6):
        raise UserError("Use a local drive for settings and certificates.")
    return p


def file_name():
    path = os.environ.get("LOCALAPPDATA")
    if not path:
        raise UserError("No local settings folder is available. Check the Windows user profile.")
    return local_drive(path) / "Freefall On-Prem" / "settings.json"


def validate(cfg):
    cfg.checked()
    if cfg.url:
        parse(cfg)
    if cfg.ca_file:
        local_drive(cfg.ca_file)
    return cfg


def load(path=None):
    p = path or file_name()
    try:
        if not p.exists():
            return Settings()
        if p.stat().st_size > 32768:
            raise ValueError
        values = json.loads(p.read_text(encoding="utf-8"))
        return validate(Settings(**values))
    except (TypeError, ValueError, OSError, UnicodeError, RecursionError, UserError):
        raise UserError(
            "Saved settings could not be read. The connection has been cleared. Enter and save it again."
        ) from None


def save(cfg, path=None):
    p = path or file_name()
    data = validate(cfg).public()
    tmp = None
    try:
        p.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=p.parent, delete=False, encoding="utf-8") as out:
            tmp = Path(out.name)
            json.dump(data, out, ensure_ascii=False, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(p)
    except OSError:
        raise UserError("Could not save settings. Check that your local Windows profile is writable.") from None
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def reset(path=None):
    p = path or file_name()
    try:
        p.unlink(missing_ok=True)
    except OSError:
        raise UserError("Could not remove saved settings. Check your Windows profile permissions.") from None
