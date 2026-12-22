"""Isolated entry point for the portable Windows edition."""

from __future__ import annotations

import os
import sys


def prepare():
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
    from offline.policy import POLICY

    POLICY.install()


def main(args):
    prepare()
    if args == ["--self-test"]:
        from offline import UserError
        from offline.checks import offline_check

        try:
            print(offline_check())
            return 0
        except UserError as exc:
            print("FAIL  " + str(exc))
            return 1
    if args:
        print("Supported option is --self-test")
        return 2
    from offline.ui import launch

    return launch()


if __name__ == "__main__":
    try:
        result = main(sys.argv[1:])
    except Exception as exc:
        message = (
            "Freefall could not start (" + type(exc).__name__ + "). Extract all files to a new local folder, "
            "then run Check offline. Your Windows policy must allow the bundled applications."
        )
        if sys.stdout is not None:
            print(message)
        elif os.name == "nt":
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "Freefall On-Prem", 0x10)
        result = 18
    sys.exit(result)
