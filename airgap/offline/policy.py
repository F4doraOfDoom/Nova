"""Use the explicit inference URL, preserving Host and SNI. Network boundaries are set by the site."""

from __future__ import annotations

import asyncio
import ipaddress
import os
import re
import socket
import ssl
import sys
from dataclasses import asdict, dataclass
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit

from . import MODEL, UserError

DNS_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9])?")
LANGUAGES = {
    "": "Auto-detect",
    "en": "English",
    "he": "Hebrew",
    "ar": "Arabic",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "uk": "Ukrainian",
    "zh": "Chinese",
    "hi": "Hindi",
    "ja": "Japanese",
    "ko": "Korean",
    "tr": "Turkish",
    "nl": "Dutch",
    "pl": "Polish",
}


def address(host):
    try:
        ip = ipaddress.ip_address(host)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            return ip.ipv4_mapped
        return ip
    except (ValueError, TypeError):
        return None


def loopback(host):
    ip = address(host)
    return ip is not None and ip.is_loopback


@dataclass(frozen=True)
class Settings:
    url: str = ""
    model: str = MODEL
    images: bool = False
    streaming: bool = True
    allow_http: bool = False
    ca_file: str = ""
    language: str = ""
    disable_thinking: bool = False
    vllm: bool = False
    effort_none: bool = False
    structured: bool = False
    max_tokens: int = 8192
    exact_path: bool = False
    wake: str = "nova"
    replies: str = "permissions"
    speaker: str = "auto"

    @property
    def thinking_mode(self):
        if not self.disable_thinking:
            return "default"
        return "vllm" if self.vllm else "none" if self.effort_none else "deepseek"

    def checked(self):
        for k, v in asdict(Settings()).items():
            if type(getattr(self, k)) is not type(v):
                raise UserError("Invalid setting. Reset the connection settings.")
        if not 256 <= self.max_tokens <= 32768:
            raise UserError("Choose a maximum reply size between 256 and 32768 tokens.")
        if self.vllm and self.effort_none:
            raise UserError("Choose a single thinking mode.")
        if self.wake not in ("nova", "computer"):
            raise UserError("Choose a supported wake word.")
        if self.replies not in ("off", "permissions", "actions") or self.speaker not in (
            "auto",
            "he",
            "en",
            "custom",
        ):
            raise UserError("Choose a supported reply mode and voice.")
        if self.language not in LANGUAGES:
            raise UserError("Choose a supported voice language or automatic detection.")
        if not self.model.strip() or len(self.model) > 190 or not self.model.isprintable():
            raise UserError("Enter the exact model ID used by your gateway.")
        if self.ca_file:
            p = Path(self.ca_file)
            if (
                not p.is_absolute()
                or self.ca_file.startswith(("\\", "//"))
                or p.suffix.lower() not in (".pem", ".crt", ".cer")
                or (os.name == "nt" and not re.fullmatch("[a-zA-Z]:", p.drive))
            ):
                raise UserError("Choose a certificate file on a local drive (.pem, .crt or .cer).")
        return self

    def public(self):
        # Only nonsecret preferences are persisted. No key, task or transcript.
        return asdict(self.checked())


@dataclass(frozen=True)
class Endpoint:
    scheme: str
    host: str
    port: int
    path: str

    @property
    def authority(self):
        return authority(self.host, self.port, self.scheme)

    @property
    def url(self):
        return f"{self.scheme}://{self.authority}{self.path}"

    def ip_url(self, ip):
        return f"{self.scheme}://{authority(ip, self.port, self.scheme)}{self.path}"


def authority(host, port, scheme):
    label = f"[{host}]" if ":" in host else host
    return label if port == (443 if scheme == "https" else 80) else f"{label}:{port}"


def parse(cfg: Settings):
    s = cfg.checked().url.strip()
    if not s:
        raise UserError("Add the address of your internal inference server in Connection.")
    if (
        len(s) > 1500
        or any(c in s for c in "\\@?#")
        or not s.isascii()
        or not s.isprintable()
        or any(c.isspace() for c in s)
    ):
        raise UserError("Use a URL without spaces, credentials, query parameters or fragments.")
    try:
        u = urlsplit(s)
        host = u.hostname
        port = u.port
    except ValueError:
        raise UserError("Check the server name, port and IPv6 brackets.") from None
    if (
        not host
        or u.scheme not in ("https", "http")
        or port == 0
        or u.netloc.endswith(":")
        or len(host) > 253
        or not re.fullmatch(r"[/A-Za-z0-9_.~:!$&'()*+,;=%-]*", u.path)
        or re.search(r"%(?![0-9A-Fa-f]{2})", u.path)
        or "%" in host
        or any(p in (".", "..") for p in u.path.split("/"))
    ):
        raise UserError("Enter an http:// or https:// address with a valid host and path.")
    if address(host) is None and not all(
        DNS_LABEL.fullmatch(label) for label in host.removesuffix(".").split(".")
    ):
        raise UserError("Check the DNS name or IP address.")
    if u.scheme == "http" and host != "localhost" and not loopback(host) and not cfg.allow_http:
        raise UserError("Use HTTPS, or explicitly allow unencrypted HTTP to this server.")
    if cfg.exact_path:
        return Endpoint(u.scheme, host, port or (443 if u.scheme == "https" else 80), u.path or "/")
    path = u.path.rstrip("/") or "/v1"
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return Endpoint(u.scheme, host, port or (443 if u.scheme == "https" else 80), path)


class SocketCounts:
    """Selected Python socket API calls, including attempts that fail before I/O.

    These are not packet counts. Direct native calls (including direct use of
    _overlapped) and other processes require independent OS tracing.
    """

    def __init__(self):
        self.installed = False
        self.external_attempts = 0
        self.lookups = 0

    def install(self):
        if not self.installed:
            sys.addaudithook(self.audit)
            if sys.platform == "win32":
                from asyncio.windows_events import IocpProactor

                self._observe_proactor(IocpProactor)
            self.installed = True

    def _observe_proactor(self, proactor):
        # CPython 3.13 uses ConnectEx, WSAConnect and WSASendTo directly,
        # bypassing socket audit events. Only install during diagnostics.
        observers = getattr(proactor, "_nova_socket_counts", None)
        if observers is not None:
            if self not in observers:
                observers.append(self)
            return
        observers = [self]
        connect, sendto = proactor.connect, proactor.sendto

        @wraps(connect)
        def observed_connect(self, conn, address):
            for counter in observers:
                counter.audit("socket.connect", (conn, address))
            return connect(self, conn, address)

        @wraps(sendto)
        def observed_sendto(self, conn, buf, flags=0, addr=None):
            for counter in observers:
                counter.audit("socket.sendto", (conn, addr))
            return sendto(self, conn, buf, flags, addr)

        proactor.connect = observed_connect
        proactor.sendto = observed_sendto
        proactor._nova_socket_counts = observers

    def audit(self, event, args):
        if not event.startswith("socket.") or not args:
            return
        if event in ("socket.gethostbyaddr", "socket.getnameinfo"):
            # Reverse lookups normally start with a numeric address. CPython
            # omits getnameinfo flags, so include even numeric-only calls.
            self.lookups += 1
        elif event in ("socket.getaddrinfo", "socket.gethostbyname"):
            host = args[0]
            if isinstance(host, bytes):
                host = host.decode("ascii", "replace")
            if host and address(host) is None:
                self.lookups += 1
        elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            target = args[-1]
            if getattr(args[0], "family", None) in (socket.AF_INET, socket.AF_INET6):
                # Connected sends can omit their destination (e.g. asyncio
                # uses sendmsg for buffered loopback writes on macOS).
                if target is None and event != "socket.connect":
                    try:
                        target = args[0].getpeername()
                    except OSError:
                        pass
                if not isinstance(target, tuple) or not target or not loopback(target[0]):
                    self.external_attempts += 1


COUNTS = SocketCounts()


async def resolve(ep: Endpoint):
    if ep.host == "localhost":
        return ("127.0.0.1", "::1")
    if address(ep.host) is not None:
        return (ep.host,)
    try:
        rows = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(
                ep.host, ep.port, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
            ),
            timeout=8,
        )
    except (OSError, TimeoutError, UnicodeError):
        raise UserError("DNS could not resolve the server. Check the host or try an IP address.") from None
    ips = tuple(dict.fromkeys(row[4][0] for row in rows))
    if not ips or any(address(ip) is None for ip in ips):
        raise UserError("DNS returned no usable server address.")
    return tuple(sorted(ips, key=lambda x: ":" in x))


def tls(cfg):
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        if cfg.ca_file:
            from .settings import local_drive

            p = local_drive(cfg.ca_file)
            if not p.is_file() or p.stat().st_size > 4 * 1024 * 1024:
                raise ValueError
            content = p.read_bytes()
            ctx.load_verify_locations(
                cadata=content.removeprefix(b"\xef\xbb\xbf").decode("ascii")
                if b"-----BEGIN CERTIFICATE-----" in content
                else content
            )
        else:
            ctx.load_default_certs(ssl.Purpose.SERVER_AUTH)
        return ctx
    except (OSError, ValueError, UnicodeError):
        raise UserError(
            "The local CA certificate could not be loaded. Choose the internal CA in PEM or DER format."
        ) from None
