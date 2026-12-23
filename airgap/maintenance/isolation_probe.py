"""Run only inside the isolated Wine test sandbox. Separate negative control, never part of the app."""

import socket
import sys

if sys.argv[1:] != ["--under-wine-sandbox"]:
    raise SystemExit("Use trace_wine.py to set up the test environment first.")

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    with socket.create_connection(listener.getsockname(), timeout=2):
        print("PASS loopback reachable")

# A documentation-only address. Never send application data or keys.
with socket.socket() as probe:
    probe.settimeout(2)
    try:
        probe.connect(("192.0.2.1", 42424))
    except OSError as exc:
        if getattr(exc, "winerror", None) != 10013:
            raise
        print("PASS non-loopback blocked with WinError 10013")
    else:
        raise SystemExit("Outside socket was permitted. Do not accept this isolation run.")

# A numeric-only query exercises the resolver tracing hook without asking a
# DNS server. A nonnumeric reserved name must fail before wire resolution.
socket.getaddrinfo("127.0.0.1", None, socket.AF_INET, socket.SOCK_STREAM, 0, socket.AI_NUMERICHOST)
try:
    socket.getaddrinfo("nova-probe.invalid", None, socket.AF_INET, socket.SOCK_STREAM, 0, socket.AI_NUMERICHOST)
except socket.gaierror:
    print("PASS numeric-only lookup rejected the reserved name")
else:
    raise SystemExit("Numeric-only resolver control failed")

# A second documentation-only destination. This is a standalone test
# program and its only payload is the literal byte below.
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
    udp.settimeout(2)
    try:
        udp.sendto(b"0", ("192.0.2.1", 42425))
    except OSError as exc:
        if getattr(exc, "winerror", None) != 10013:
            raise
        print("PASS non-loopback UDP blocked with WinError 10013")
    else:
        raise SystemExit("Outside UDP was permitted. Do not accept this isolation run.")
