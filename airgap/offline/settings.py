"""Per-user nonsecret preferences. No config in the working directory or beside the ZIP."""

from __future__ import annotations

import ctypes
import json
import os
import tempfile
from dataclasses import replace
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


def validate(cfg, *, check_drive=True):
    cfg.checked()
    if cfg.url:
        parse(cfg)
    if cfg.ca_file and check_drive:
        local_drive(cfg.ca_file)
    return cfg


def load(path=None):
    p = path or file_name()
    try:
        if not p.exists():
            return Settings()
        if p.stat().st_size > 32768:
            raise ValueError
        values = json.loads(p.read_text(encoding="utf-8-sig"))
        # A disconnected local CA drive must not erase the other preferences.
        # The TLS loader checks the drive again before reading any certificate.
        return validate(Settings(**values), check_drive=False)
    except (TypeError, ValueError, OSError, UnicodeError, RecursionError, UserError):
        raise UserError(
            "Saved settings could not be read. The file is unchanged. Fix it or use Forget connection."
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


def bearer(cfg, credential):
    """Never fetch a service credential for an implicit or changed destination."""
    if not credential or not any(credential):
        return ""
    endpoint, key = credential
    # Accept the same configured API base or its resolved URL. Never infer a
    # new destination for exact paths, or compare only the origin.
    paired = bool(cfg.url and key and endpoint and parse(cfg).url == endpoint)
    if not paired and cfg.url and key and endpoint and not cfg.exact_path:
        supplied = parse(replace(cfg, url=endpoint, exact_path=True))
        paired = supplied.url.rstrip("/") == parse(cfg).url.removesuffix("/chat/completions")
    if not paired:
        raise UserError(
            "NOVA_ENDPOINT must match the saved API base or full request URL. The process key was not loaded."
        )
    if not key.isascii() or not key.isprintable() or " " in key or len(key) > 4096:
        raise UserError("The process bearer key must be a single token.")
    return key
