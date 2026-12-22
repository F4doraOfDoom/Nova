"""No discovery, automatic fallback, or inherited network configuration.

Resolve only the supplied host. Reject mixed private/public answers, pin a vetted
numeric destination for the request and retain the original name for Host/SNI.
The audit hook is a second check for Python sockets. It isn't a host firewall.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import os
import re
import socket
import ssl
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import MODEL, UserError

RANGES = tuple(
    map(
        ipaddress.ip_network,
        (
            "127.0.0.0/8",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "100.64.0.0/10",
            "::1/128",
            "fc00::/7",
        ),
    )
)
DNS_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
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


def private(host):
    ip = address(host)
    return ip is not None and any(ip in network for network in RANGES)


def loopback(host):
    ip = address(host)
    return ip is not None and ip.is_loopback


@dataclass(frozen=True)
class Settings:
    url: str = ""
    model: str = MODEL
    images: bool = True
    streaming: bool = True
    allow_http: bool = False
    ca_file: str = ""
    language: str = ""
    disable_thinking: bool = False

    def checked(self):
        for k, v in asdict(Settings()).items():
            if type(getattr(self, k)) is not type(v):
                raise UserError("Invalid setting. Reset the connection settings.")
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
        # Only these seven settings and the language are ever persisted. No key, task or transcript.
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
    s = cfg.checked().url.strip().rstrip("/")
    if not s:
        raise UserError("Add the address of your internal inference server in Connection.")
    if (
        len(s) > 1500
        or any(c in s for c in "\\@?#%")
        or not s.isascii()
        or not s.isprintable()
        or any(c.isspace() for c in s)
    ):
        raise UserError("Use the internal URL without spaces, credentials, query parameters or fragments.")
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
        or not re.fullmatch(r"[/A-Za-z0-9_.~-]*", u.path)
        or any(p in (".", "..") for p in u.path.split("/"))
    ):
        raise UserError("Enter an http:// or https:// address with a valid host and path.")
    ip = address(host)
    if ip is not None:
        if not private(host):
            raise UserError("Public and link-local destinations are blocked. Use an internal address.")
    elif not all(DNS_LABEL.fullmatch(label) for label in host.split(".")):
        raise UserError("Check the internal DNS name.")
    if u.scheme == "http" and host != "localhost" and not loopback(host) and not cfg.allow_http:
        raise UserError("Use HTTPS, or explicitly allow unencrypted HTTP for this private network.")
    path = u.path or "/v1"
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return Endpoint(u.scheme, host, port or (443 if u.scheme == "https" else 80), path)


class SocketPolicy:
    """The desktop app runs only one session/check at a time. Loopback is always available."""

    def __init__(self):
        self.host = None
        self.destinations = frozenset()
        self.installed = False
        self.denied = 0
        self.external_attempts = 0
        self.lookups = 0

    def install(self):
        if not self.installed:
            sys.addaudithook(self.audit)
            self.installed = True

    def refuse(self):
        self.denied += 1
        raise PermissionError("Outside the Freefall on-prem network policy.")

    def audit(self, event, args):
        if not event.startswith("socket."):
            return
        if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
            host = args[0]
            if isinstance(host, bytes):
                host = host.decode("ascii", "replace")
            if loopback(host):
                return
            if host and (host == self.host or any(a == host for a, _ in self.destinations)):
                if address(host) is None:
                    self.lookups += 1
                return
            self.refuse()
        if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"):
            sock, target = args[0], args[-1]
            if sock.family not in (socket.AF_INET, socket.AF_INET6):
                return
            if not isinstance(target, tuple) or len(target) < 2:
                self.refuse()
            host, port = target[:2]
            if loopback(host):
                return
            # Windows Proactor sockets bind an ephemeral source before ConnectEx.
            if event == "socket.bind" and host in ("", "0.0.0.0", "::") and port == 0:
                return
            self.external_attempts += 1
            if event != "socket.connect" or (host, port) not in self.destinations or not private(host):
                self.refuse()

    @contextlib.contextmanager
    def grant(self, destinations):
        if self.destinations or not all(private(ip) for ip, _ in destinations):
            raise UserError("Could not authorize the private destination.")
        self.destinations = frozenset(destinations)
        try:
            yield
        finally:
            self.destinations = frozenset()


POLICY = SocketPolicy()


async def resolve(ep: Endpoint):
    if ep.host == "localhost":
        return ("127.0.0.1", "::1")
    if address(ep.host) is not None:
        if not private(ep.host):
            raise UserError("Blocked a non-private IP address.")
        return (ep.host,)
    if POLICY.host is not None:
        raise UserError("Another connection is being checked.")
    POLICY.host = ep.host
    try:
        rows = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(
                ep.host, ep.port, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
            ),
            timeout=8,
        )
    except (OSError, TimeoutError, UnicodeError):
        raise UserError(
            "Internal DNS could not resolve the server. Check the host or use a private IP."
        ) from None
    finally:
        POLICY.host = None
    ips = tuple(dict.fromkeys(row[4][0] for row in rows))
    if not ips or not all(private(ip) for ip in ips):
        raise UserError("The name resolves outside the permitted private ranges. No model data was sent.")
    return tuple(sorted(ips, key=lambda x: ":" in x))


def tls(cfg):
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        if cfg.ca_file:
            p = Path(cfg.ca_file)
            if not p.is_file() or p.stat().st_size > 4 * 1024 * 1024:
                raise ValueError
            content = p.read_bytes()
            ctx.load_verify_locations(
                cadata=content.decode("ascii") if b"-----BEGIN CERTIFICATE-----" in content else content
            )
        else:
            ctx.load_default_certs(ssl.Purpose.SERVER_AUTH)
        return ctx
    except (OSError, ValueError, UnicodeError):
        raise UserError(
            "The local CA certificate could not be loaded. Choose the internal CA in PEM or DER format."
        ) from None
