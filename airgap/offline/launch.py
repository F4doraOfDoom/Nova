"""Open an explicitly approved browser address. Never hand an untrusted string to a shell or URL handler."""

from __future__ import annotations

import ctypes
import ntpath
import re
import subprocess
import tempfile
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlsplit

from . import UserError

ADDRESS = "Enter a complete http:// or https:// address with no spaces or credentials in Desktop voice."


# Preserve ordinary Windows profile and site connectivity settings, not arbitrary
# service credentials, diagnostic hooks, model/test flags or runtime overrides.
_BROWSER_KEYS = frozenset(
    """
    PATH SYSTEMROOT SYSTEMDRIVE WINDIR COMSPEC PATHEXT OS PUBLIC PROGRAMDATA
    PROGRAMFILES PROGRAMFILES(X86) PROGRAMW6432 COMMONPROGRAMFILES
    COMMONPROGRAMFILES(X86) COMMONPROGRAMW6432 ALLUSERSPROFILE TEMP TMP
    APPDATA LOCALAPPDATA USERPROFILE USERNAME HOMEDRIVE HOMEPATH HOMESHARE
    USERDOMAIN USERDOMAIN_ROAMINGPROFILE USERDNSDOMAIN COMPUTERNAME LOGONSERVER
    SESSIONNAME PROCESSOR_ARCHITECTURE PROCESSOR_ARCHITEW6432 NUMBER_OF_PROCESSORS
    LANG LANGUAGE LC_ALL LC_CTYPE TZ ONEDRIVE ONEDRIVECOMMERCIAL ONEDRIVECONSUMER
    HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY SSL_CERT_FILE SSL_CERT_DIR
    REQUESTS_CA_BUNDLE CURL_CA_BUNDLE
""".split()
)
_browser_environment = None


def _browser_path(path, runtime):
    # Do not resolve PATH entries on disk. An enterprise PATH may include
    # remote shares. Ignore relative entries (including an empty current dir).
    root = ntpath.normcase(ntpath.normpath(runtime)).removeprefix("\\\\?\\")
    if ntpath.basename(root) == "runtime" and ntpath.basename(ntpath.dirname(root)):
        root = ntpath.dirname(root)
    keep = []
    for entry in path.split(";"):
        clean = entry.strip().strip('"').strip()
        if '"' in clean or "%" in clean:
            continue
        normal = ntpath.normcase(ntpath.normpath(clean)).removeprefix("\\\\?\\")
        if not ntpath.splitdrive(normal)[0] or not ntpath.isabs(normal):
            continue
        if normal != root and not normal.startswith(root + "\\"):
            keep.append(entry)
    return ";".join(keep)


def remember_environment(environ, runtime):
    """Called once by start.prepare before Nova changes process settings."""
    global _browser_environment
    if _browser_environment is not None:
        return
    original = {key.upper(): value for key, value in environ.items() if key.upper() in _BROWSER_KEYS}
    original["PATH"] = _browser_path(original.get("PATH", ""), runtime)
    _browser_environment = MappingProxyType(original)


def website(text):
    if not isinstance(text, str) or not text.isascii() or not text.isprintable() or len(text) > 1400:
        raise UserError(ADDRESS)
    if any(ch in text for ch in '\\<>"`{}|^') or re.search(r"\s|%(?![A-Fa-f0-9]{2})|%0[ad]", text, re.I):
        raise UserError(ADDRESS)
    try:
        u = urlsplit(text)
        h = u.hostname
        if (
            u.scheme not in ("http", "https")
            or not h
            or len(h) > 253
            or "@" in u.netloc
            or "%" in u.netloc
            or u.port == 0
            or u.netloc.endswith(":")
        ):
            raise ValueError
        if ":" in h:
            import ipaddress

            ipaddress.IPv6Address(h)
            if u.netloc.lower() != "[" + h + "]" + (":" + str(u.port) if u.port else ""):
                raise ValueError
        elif not all(
            re.fullmatch(r"[a-zA-Z0-9_](?:[a-zA-Z0-9_-]{0,61}[a-zA-Z0-9_])?", p)
            for p in h.rstrip(".").split(".")
        ):
            raise ValueError
    except (ValueError, UnicodeError):
        raise UserError(ADDRESS) from None
    return text


def address_file():
    from . import settings

    return settings.file_name().with_name("chrome-address.txt")


def saved_site():
    try:
        p = address_file()
        if p.exists() and p.stat().st_size <= 2000:
            return website(p.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, UserError):
        pass
    return ""


def save_site(text):
    p = address_file()
    tmp = None
    try:
        if not text:
            p.unlink(missing_ok=True)
            return
        text = voice_url(text)
        p.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile("w", encoding="ascii", dir=p.parent, delete=False) as fp:
            tmp = Path(fp.name)
            fp.write(text)
        tmp.replace(p)
    except OSError:
        raise UserError("Cannot update the Chrome shortcut. Check your local Windows profile.") from None
    finally:
        if tmp:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def known_folder(code):
    from . import settings

    # SHGetFolderPathW, read the installation roots from Windows, never PATH.
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, code, None, 0, buf) == 0 and buf.value:
        return settings.local_drive(buf.value)
    return None


def program(kind):
    if kind == "site":
        for code in (38, 42, 28):
            path = known_folder(code)
            if path:
                exe = path / "Google/Chrome/Application/chrome.exe"
                if exe.is_file():
                    return exe
        raise UserError("Google Chrome was not found in its usual installation folders.")
    raise UserError("Unsupported application.")


def start(exe, argument, cancel=None):
    if cancel is not None and cancel.is_set():
        raise UserError("Stopped before opening the app.")
    if _browser_environment is None:
        raise UserError("Restart Nova before opening an app. The original Windows settings are unavailable.")
    try:
        subprocess.Popen(
            [str(exe)] if argument is None else [str(exe), str(argument)],
            cwd=exe.parent,
            env=dict(_browser_environment),
            shell=False,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        raise UserError("Windows refused to start the app. Check that it is installed and allowed.") from None


def chrome(text, cancel=None):
    url = website(text)
    start(program("site"), url, cancel)


def blank(cancel=None):
    start(program("site"), "about:blank", cancel)


def voice_url(text):
    address = website(text)
    if len(address) > 144 or "?" in address or "#" in address:
        raise UserError("Use a short address without a query or fragment for voice.")
    return address


def current_url(text):
    """Accept only short, plain HTTP(S) destinations for a cross-browser handoff.

    Reject common secret-bearing routes. A short public-looking path may
    still be private, so the full literal destination needs human review.
    """
    refused = "This page address is unsuitable for voice. Open a short public address without private data."
    try:
        address = voice_url(text)
    except UserError:
        raise UserError(refused) from None
    url = urlsplit(address)
    if (
        not address.startswith(("http://", "https://"))
        or not re.fullmatch(r"[A-Za-z0-9./_-]*", url.path)
        or any(part in (".", "..") for part in url.path.split("/"))
        or "//" in url.path
        or re.search(
            r"(?:^|[./_-])(?:auth|oauth2?|login|signin|token|password|passwd|reset|secret|session|"
            r"key|apikey|invite|invitation|sso|callback|authenticate|verify|validation|magic|access|"
            r"credential|credentials|ticket|signature)(?:[./_-]|$)",
            url.path,
            re.I,
        )
        or re.search(r"[a-zA-Z0-9]{20,}|[0-9]{7,}|[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-", url.path)
        or any(part.startswith("xn--") for part in url.hostname.split("."))
    ):
        raise UserError(refused)
    return address
