"""Isolated entry point for the portable Windows edition."""

from __future__ import annotations

import os
import sys


def prepare():
    # Transfer only this explicitly paired credential to the launcher.
    # Remove it before any libraries or desktop helper processes can inherit it.
    credential = (os.environ.pop("NOVA_ENDPOINT", ""), os.environ.pop("NOVA_BEARER", ""))
    from offline.launch import remember_environment

    remember_environment(os.environ, os.path.dirname(os.path.abspath(__file__)))
    # Clear inherited service credentials and discovery settings in this process only.
    for name in tuple(os.environ):
        k = name.upper()
        if (
            k.startswith(
                (
                    "FREEFALL_",
                    "OPENAI_",
                    "DEEPSEEK_",
                    "AZURE_OPENAI_",
                    "PYTHON",
                    "QT_",
                    "QML_",
                    "PYSIDE",
                    "HF_",
                    "ORT_",
                )
            )
            or k.endswith(("_PROXY", "_API_KEY"))
            or k
            in {
                "SSL_CERT_FILE",
                "SSL_CERT_DIR",
                "SSLKEYLOGFILE",
                "REQUESTS_CA_BUNDLE",
                "CURL_CA_BUNDLE",
                "SD_ENABLE_ASIO",
                "QT_PLUGIN_PATH",
                "CURL_HOME",
                "TCL_LIBRARY",
                "QML2_IMPORT_PATH",
            }
        ):
            os.environ.pop(name, None)
    os.environ.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TRANSFORMERS_OFFLINE="1",
        DO_NOT_TRACK="1",
        OPENBLAS_NUM_THREADS="1",
        NO_PROXY="*",
        QT_STYLE_OVERRIDE="Fusion",
    )
    if os.name == "nt":
        folder = os.path.dirname(os.path.abspath(__file__))
        os.chdir(folder)
        os.environ["PATH"] = os.pathsep.join(
            [folder, os.path.join(os.environ["SystemRoot"], "System32"), os.environ["SystemRoot"]]
        )

    return credential


HELP = """Nova | Windows x64

Launch without flags to open the desktop app.
  --version         Print package version
  --help            Print this list
  --self-test        Verify files, voice, loopback, screen reading and 20 local E5 scrolls
  --self-test-model  As above, then 20 scrolls with the saved inference server
  --benchmark-commands   Run the bilingual offline routing benchmark
  --benchmark        Time 20 local E5 commands through test-window repaint
  --benchmark-english  Same, with only the English speech model enabled
  --benchmark-hebrew   Same, with two Hebrew recordings and only the Hebrew recognizer
  --benchmark-direct   Time 20 direct commands with no language model
  --benchmark-model  Time 20 commands through the saved server and repaint
  --check-settings  Validate local settings without contacting any server
  --check-model     Test the saved inference endpoint using generated samples

For an authenticated model check, pass NOVA_ENDPOINT (exact final URL)
and NOVA_BEARER together in the process environment. Never pass keys as arguments.
Exit codes: 0 checks passed, 1 failure, 2 invalid arguments, 3 speed goal missed.
Use Nova.exe --help | Out-Host in PowerShell to wait for console output."""


def main(args):
    credential = prepare()
    from offline import VERSION, UserError

    if not args:
        from offline.ui import launch

        return launch(credential)
    if args == ["--version"]:
        print("Nova " + VERSION + " (Windows x64)")
        return 0
    if args == ["--help"]:
        print(HELP)
        return 0

    def export(row):
        import json

        if not row.active and row.profile in (
            "warm_model",
            "warm_e5",
            "model_scroll",
            "scroll_test",
            "e5_scroll",
        ):
            print(
                json.dumps(
                    dict(
                        trial=row.number,
                        profile=row.profile,
                        language=row.language,
                        sample=row.sample,
                        outcome=row.outcome,
                        full_ms=row.full,
                        stage_ms=dict(row.stages),
                        detail_ms=dict(row.extra),
                    )
                ),
                flush=True,
            )

    def speed_status(*series):
        import json

        from offline.action_test import TRIALS
        from offline.timings import GOAL_MS

        passed = True
        for speed in series:
            if speed is None:
                continue
            if len(speed.rows) != TRIALS:
                raise UserError("Incomplete timing series.")
            values = [r.full for r in speed.rows]
            result = dict(
                profile=speed.rows[0].profile,
                language=speed.rows[0].language,
                input="synthetic_audio",
                endpoint="test_window_repaint",
                trials=len(values),
                goal_ms=GOAL_MS,
                met=speed.passed,
                under=sum(value < GOAL_MS for value in values),
                elapsed_ms=values,
                by_language_ms=speed.by_language,
            )
            print("NOVA_SPEED " + json.dumps(result, separators=(",", ":"), allow_nan=False), flush=True)
            passed &= speed.passed
        return 0 if passed else 3

    try:
        server = None
        if args in (["--self-test-model"], ["--benchmark-model"]):
            from offline import settings

            cfg = settings.load()
            if not cfg.url:
                raise UserError("Save a model in Connection first. For local checks only use --self-test.")
            server = cfg, settings.bearer(cfg, credential)
            print(
                "Model test enabled. One warm-up and up to 20 fixed text requests to the saved server. No audio, app data or screenshots."
            )
        if args == ["--benchmark-commands"]:
            import json
            import threading

            from offline.acceptance import run

            result = run(threading.Event())
            print(result.describe())
            print("NOVA_BENCHMARK " + json.dumps(dict(suite="commands", **result.metrics())))
            return int(bool(result.failures))
        if args in (["--self-test"], ["--self-test-model"]):
            from offline.checks import offline_check

            checked = offline_check(server=server, post=export)
            print(checked)
            code = speed_status(checked.speed, checked.with_model)
            if checked.server_failed or (server and checked.with_model is None):
                print("FAIL  Server test incomplete. Only local timings are available.")
                return 1
            return code
        elif args in (
            ["--benchmark"],
            ["--benchmark-model"],
            ["--benchmark-english"],
            ["--benchmark-hebrew"],
            ["--benchmark-direct"],
        ):
            import threading

            from offline.action_test import battery

            engine = "direct" if args == ["--benchmark-direct"] else "e5"
            speed = battery(
                threading.Event(),
                export,
                print,
                server=server,
                engine=engine,
                language={"--benchmark-english": "en", "--benchmark-hebrew": "he"}.get(args[0], ""),
            )
            return speed_status(speed)
        elif args in (["--check-settings"], ["--check-model"]):
            from offline import settings
            from offline.gateway import Gateway, check_connection

            cfg = settings.load()
            key = settings.bearer(cfg, credential)
            Gateway(cfg, key)
            if args == ["--check-model"]:
                import asyncio

                _, message = asyncio.run(check_connection(cfg, key))
                print(message)
            else:
                print("Settings valid. " + ("Endpoint configured." if cfg.url else "Local commands only."))
        else:
            print(HELP)
            return 2
        return 0
    except UserError as exc:
        print("FAIL  " + str(exc))
        return 1


if __name__ == "__main__":
    try:
        result = main(sys.argv[1:])
    except Exception as exc:
        message = (
            "Nova could not start (" + type(exc).__name__ + "). Extract all files to a new local folder, "
            "then run Check offline. Your Windows policy must allow the bundled applications."
        )
        if sys.stdout is not None:
            print(message)
        elif os.name == "nt":
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "Nova", 0x10)
        result = 18
    sys.exit(result)
