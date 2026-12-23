"""Build both Nova clients from isolated copies of the pinned Rust source."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from stage import BASE, ROOT, RT, SRC

TARGET_TRIPLE = "x86_64-pc-windows-gnu"


def guard_background(clients):
    """Apply to both isolated, already patched clients. Fail on upstream drift."""
    src = clients / "windows/src"

    def edit(file, before, after, count=1):
        path = src / file
        text = path.read_text(encoding="utf-8")
        if text.count(before) != count:
            raise ValueError(f"Review the Windows background binding in {file}")
        path.write_text(text.replace(before, after), encoding="utf-8")

    start = (
        "    let backends = win::backends(target, a.mode == freefall_client_core::protocol::Mode::Background)?;"
    )
    edit(
        "lib.rs",
        start,
        """    if a.mode == freefall_client_core::protocol::Mode::Background {
        let approved = target.ok_or("no_target_app")?;
        win::nova_target::background(approved)?;
        win::nova_target::checked_windows(approved)?;
    }
"""
        + start,
    )
    # One checked snapshot for the same-process window list consumed below.
    for path in ("win/ax.rs", "win/capture.rs"):
        edit(
            path,
            "let windows = probe::windows();",
            "let windows = super::nova_target::checked_windows(target)?;",
        )
    live = '        let live = self.store.get(found.handle).ok_or("stale_target")?.clone();'
    guard = """
        if self.background {
            super::nova_target::background_element(&self.uia, &live, target)?;
        }"""
    edit("win/ax.rs", live, live + guard)
    plan = "        let act = uia::plan_act(&e, action, current.as_deref(), self.background)?;"
    edit("win/ax.rs", plan, plan + guard)
    # Cover keys, wheel, characters, pointer messages and cleanup at the
    # common post call, without changing foreground's process predicates.
    messages = "    let msgs = background::messages(events)?;"
    edit(
        "win/input.rs",
        messages,
        messages
        + """
    super::nova_target::checked_windows(target)?;
    let post = |h, msg, wparam, lparam| {
        super::nova_target::destination(h, target)?;
        post(h, msg, wparam, lparam)
    };""",
    )


def prepare(controls=True):
    clients = BASE / ("build/controls/clients" if controls else "build/visual/clients")
    if clients.exists():
        shutil.rmtree(clients)
    shutil.copytree(ROOT / "clients", clients, ignore=shutil.ignore_patterns("target", ".git", "__pycache__"))
    for patch in sorted((SRC / "patches").glob("*.patch")):
        env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(clients.parent.resolve()))
        for flags in (["--check"], []):
            subprocess.run(
                ["git", "apply", "--no-index", "--whitespace=error", *flags, str(patch)],
                cwd=clients,
                env=env,
                check=True,
            )
    target = clients / "windows/src/win/nova_target.rs"
    shutil.copyfile(SRC / "launcher/target.rs", target)
    if "nova_target::button" not in (target.parent / "ax.rs").read_text(encoding="utf-8"):
        raise ValueError("Windows target guards missing. Review the downstream patch.")
    guard_background(clients)
    if not controls:
        return clients
    path = clients / "windows/src/win/capture.rs"
    old = path.read_text(encoding="utf-8")
    a = old.index("#[derive(Clone, Copy, PartialEq, Eq)]\nstruct Monitor")
    b = old.index("pub struct WinCapture", a)
    c = old.index("    fn displays(&self)", b)
    d = old.index("    fn grab(&mut self", c)
    text = (SRC / "launcher/controls.rs").read_text(encoding="utf-8")
    text = text.replace("// INSERT ORIGINAL MONITOR ENUMERATION", old[a:b].rstrip())
    text = text.replace("    // INSERT ORIGINAL DISPLAY AND WINDOW GEOMETRY", old[c:d].rstrip())
    if any(s in text for s in ("D3D11", "GraphicsCapture", "BitBlt", "PrintWindow", "INSERT ORIGINAL")):
        raise ValueError("unexpected controls-only implementation")
    path.write_text(text, encoding="utf-8")
    mod = clients / "windows/src/win/mod.rs"
    original = mod.read_text(encoding="utf-8")
    anchor = "ax: Box::new(ax::WinAx::new(background)?),"
    if original.count(anchor) != 1:
        raise ValueError("review the Windows backend before updating")
    mod.write_text(
        original.replace(
            anchor,
            """ax: if std::env::var_os("FREEFALL_DIRECT_INPUT_ONLY").is_some() {
            Box::new(capture::Direct)
        } else {
            Box::new(ax::WinAx::new(background)?)
        },""",
        ),
        encoding="utf-8",
    )
    lib = clients / "windows/src/lib.rs"
    lib.write_text(
        lib.read_text(encoding="utf-8").replace(
            "Windows draws a yellow border around what is shared.", "No screenshots are taken."
        ),
        encoding="utf-8",
    )
    main = clients / "windows/src/main.rs"
    entry = main.read_text(encoding="utf-8")
    if entry.count("fn main() {") != 1:
        raise ValueError("Review the Windows client entry point.")
    shutil.copyfile(SRC / "launcher/focus.rs", main.with_name("nova_focus.rs"))
    main.write_text(
        "mod nova_focus;\n"
        + entry.replace(
            "fn main() {",
            """fn main() {
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--nova-check-focus")) {
        std::process::exit(nova_focus::check());
    }
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--nova-find-label")) {
        std::process::exit(nova_focus::locate());
    }""",
        ),
        encoding="utf-8",
    )
    return clients


def build():
    for controls in (False, True):
        compile_client(controls)


def compile_client(controls):
    clients = prepare(controls)
    target = BASE / ("build/rust" if controls else "build/rust-visual")
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(target)
    flags = []
    for prefix, replacement in [
        (Path.home(), "/home"),
        (BASE, "/build"),
        (clients, "/freefall/clients"),
        (os.environ.get("CARGO_HOME", Path.home() / ".cargo"), "/cargo"),
        (os.environ.get("RUSTUP_HOME", Path.home() / ".rustup"), "/rustup"),
    ]:
        flags.append(f"--remap-path-prefix={Path(prefix).resolve()}={replacement}")
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(flags)
    subprocess.run(
        [
            "cargo",
            "build",
            "--locked",
            "--offline",
            "--release",
            "--target",
            TARGET_TRIPLE,
            "-p",
            "freefall-windows",
            "--bin",
            "freefall-windows",
        ],
        cwd=clients,
        env=env,
        check=True,
    )
    RT.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        target / TARGET_TRIPLE / "release/freefall-windows.exe",
        RT / ("FreefallControls.exe" if controls else "freefall-windows.exe"),
    )


if __name__ == "__main__":
    build()
