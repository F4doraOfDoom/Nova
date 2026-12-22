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
