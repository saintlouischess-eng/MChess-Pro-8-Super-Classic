"""Install the local engine, book and matching Classic graphics."""
import argparse
import hashlib
import json
from pathlib import Path
import queue
import shutil
import sys
import tempfile
import threading
import zlib

from provision_graphics import LEGACY_SHA256, provision_graphics
from runtime_components import (
    COMPONENT_BOOK, COMPONENT_ENGINE, LICENSE, MANIFEST, PAYLOAD, check_destination,
    local_component_dir, components_ready, install_lock, previous_directory, recover_install,
    rename_component_directory, verify_install, verify_payload,
)


def private_binaries(source, stage):
    # Offsets refer only to the named private release. Authenticate the complete
    # immutable buffer before reading any streams. Nothing in it is executed.
    data = Path(source).read_bytes()
    if hashlib.sha256(data).hexdigest() != LEGACY_SHA256:
        raise ValueError("Choose the original private Super Classic 1.0 GUI executable.")
    streams = {COMPONENT_ENGINE: (13667274, 22329895), COMPONENT_BOOK: (9357354, 3779300),
               LICENSE: (38583206, 2144)}
    for name, (start, length) in streams.items():
        (stage / name).write_bytes(zlib.decompress(data[start:start + length]))


def commit_install(stage, destination):
    previous = previous_directory(destination)
    recover_install(destination)
    check_destination(destination)
    replaced = previous
    if previous.exists():
        # Keep a previously retained backup available until the new generation
        # is visible, including when the current target itself needs repair.
        check_destination(previous)
        replaced = stage.parent / "replaced"
    if destination.exists():
        rename_component_directory(destination, replaced)
    try:
        rename_component_directory(stage, destination)
    except OSError:
        if replaced.exists() and not destination.exists():
            rename_component_directory(replaced, destination)
        raise
    if previous.exists():
        try:
            shutil.rmtree(previous)
        except OSError:
            # An open Windows handle can delay cleanup. The new pack is complete.
            pass


def install_components(output=None, *, classic_exe=None, prepared=None, upstream_engine=None,
                       capture=None, title=None, variants=None, alternate_board=None,
                       super_archive=None, zig_archive=None, progress=None):
    """Install atomically from one verified local source. Return the installed directory."""
    destination = Path(output).absolute() if output is not None else local_component_dir()
    if sum(bool(item) for item in (classic_exe, prepared, upstream_engine)) != 1:
        raise ValueError("Choose the private Classic EXE, a prepared component pack, or the upstream v1.0 engine.")
    if upstream_engine:
        if not (capture and title and bool(variants) != bool(alternate_board)):
            raise ValueError("Choose the matching board PNG, a full DOS title or Classic title PNG, and either the four-tile folder or a second board capture.")
    elif any((capture, variants, alternate_board, super_archive, zig_archive)) or (title and prepared):
        raise ValueError("Additional board and build inputs are available only for the upstream-engine installation.")
    report = progress or (lambda message: None)
    check_destination(destination)
    with install_lock(destination), tempfile.TemporaryDirectory(dir=destination.parent, prefix=".classic-build-") as temporary:
        recover_install(destination)
        stage = Path(temporary) / "pack"
        stage.mkdir()
        if prepared:
            report("Checking the prepared local pack…")
            source = Path(prepared)
            if (source / MANIFEST).is_file():
                verify_install(source)
            else:
                verify_payload(source)
            for name in PAYLOAD:
                target = stage / name
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(source / name, target)
        elif classic_exe:
            report("Recovering the verified local engine, book and Classic graphics…")
            private_binaries(classic_exe, stage)
            provision_graphics(stage / "graphics", classic_exe=classic_exe, title=title)
        else:
            report("Checking the board, piece artwork and title…")
            provision_graphics(stage / "graphics", capture=capture, title=title,
                               variants=variants, alternate_board=alternate_board)
            from release_build_native import build_components
            build_components(upstream_engine, stage, super_archive=super_archive,
                             zig_archive=zig_archive, progress=report)
        report("Verifying the complete component pack…")
        hashes = verify_payload(stage)
        (stage / MANIFEST).write_text(json.dumps({"version": "1.0", "sha256": hashes}, indent=2) + "\n",
                                      encoding="utf-8")
        commit_install(stage, destination)
    return destination


def ensure_components(root, *, force=False):
    """Show the modal first-run/repair window on the Tk thread. Return True when usable."""
    import tkinter as tk
    from tkinter import filedialog, ttk

    if not force and components_ready():
        return True
    win = tk.Toplevel(root)
    win.title("Super Classic component setup")
    win.resizable(True, False)
    frame = ttk.Frame(win, padding=16)
    frame.grid(sticky="nsew")
    win.columnconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)
    ttk.Label(frame, text="Set up MChess Pro 8 Super Classic", font=("Segoe UI", 14, "bold")).grid(sticky="w")
    ttk.Label(frame, text="Choose the local material you own to install the engine, book and matching Classic screen.",
              wraplength=610).grid(sticky="w", pady=(3, 12))
    modes = (("Private Classic 1.0 GUI executable", "classic_exe"),
             ("Previously prepared component folder", "prepared"),
             ("Build from the official upstream v1.0 engine and matching graphics", "upstream_engine"))
    choice = tk.StringVar(win, "classic_exe")
    fields_frame = ttk.Frame(frame)
    fields_frame.columnconfigure(1, weight=1)
    values = {}
    field_labels = {
        "classic_exe": ("Private Classic GUI EXE", "*.exe"),
        "prepared": ("Folder containing the engine, DLL and graphics", None),
        "upstream_engine": ("Upstream mchess-windows-x64.exe", "*.exe"),
        "capture": ("Board after 1.g4 d5 2.a3 Bxg4", "*.png"),
        "title": ("Complete DOS title or Classic startup PNG", "*.png"),
        "variants": ("Folder with four 47×47 king/queen tiles", None),
        "alternate_board": ("Second board with swapped kings/queens", "*.png"),
        "super_archive": ("Cached Super source ZIP (optional)", "*.zip"),
        "zig_archive": ("Cached Zig compiler ZIP (optional)", "*.zip"),
    }
    descriptions = {
        "classic_exe": "Select the original private “MChess Pro 8 Super Classic.exe”. Setup can recover the original graphics and window icon directly from it.",
        "prepared": "Select the component folder from an earlier local setup. It contains the Classic engine, book_display.dll, engine license and graphics folder.",
        "upstream_engine": "Use the Windows x64 v1.0 engine, the original 640×480 board capture and a full PNG of the DOS title. For the alternate pieces, select the four-tile folder or a second 640×480 DOS board (White Kd1/Qe1, Black Kd8/Qe8). Git for Windows is required. Setup downloads pinned Super source and Zig unless you supply cached ZIPs.",
    }
    mode_fields = {"classic_exe": ("classic_exe",), "prepared": ("prepared",),
                   "upstream_engine": ("upstream_engine", "capture", "title", "variants",
                                       "alternate_board", "super_archive", "zig_archive")}
    description = tk.StringVar(win)
    status = tk.StringVar(win)
    events = queue.Queue()
    installed = False
    running = False

    def browse(name):
        label, pattern = field_labels[name]
        if pattern is None:
            path = filedialog.askdirectory(parent=win, title=label)
        else:
            path = filedialog.askopenfilename(parent=win, title=label, filetypes=[(pattern, pattern), ("All files", "*.*")])
        if path:
            values[name].set(path)

    def show_fields():
        for child in fields_frame.winfo_children():
            child.destroy()
        mode = choice.get()
        description.set(descriptions[mode])
        status.set("")
        for row, name in enumerate(mode_fields[mode]):
            label, _ = field_labels[name]
            if name not in values:
                values[name] = tk.StringVar(win)
            ttk.Label(fields_frame, text=label).grid(row=row, column=0, sticky="w", padx=(0, 6), pady=3)
            ttk.Entry(fields_frame, textvariable=values[name], width=36).grid(row=row, column=1, sticky="ew", pady=3)
            ttk.Button(fields_frame, text="Browse…", command=lambda n=name: browse(n)).grid(row=row, column=2, padx=(5, 0))

    radios = []
    for row, (label, key) in enumerate(modes, start=2):
        radio = ttk.Radiobutton(frame, text=label, value=key, variable=choice, command=show_fields)
        radio.grid(row=row, column=0, sticky="w")
        radios.append(radio)
    ttk.Label(frame, textvariable=description, wraplength=620, justify="left").grid(row=5, sticky="ew", pady=(10, 8))
    fields_frame.grid(row=6, sticky="ew")
    ttk.Label(frame, textvariable=status, wraplength=620, justify="left").grid(row=7, sticky="ew", pady=(8, 3))
    bar = ttk.Progressbar(frame, mode="indeterminate")
    bar.grid(row=8, sticky="ew")
    bar.grid_remove()
    buttons = ttk.Frame(frame)
    buttons.grid(row=9, sticky="e", pady=(8, 0))

    def close():
        if not running:
            win.destroy()

    def busy(value):
        for widget in [*radios, *fields_frame.winfo_children(), install_button, close_button]:
            widget.state(["disabled"] if value else ["!disabled"])
        if value:
            bar.grid()
            bar.start(12)
        else:
            bar.stop()
            bar.grid_remove()

    def poll():
        nonlocal running, installed
        try:
            while True:
                kind, message = events.get_nowait()
                if kind == "status":
                    status.set(message)
                elif kind == "error":
                    running = False
                    busy(False)
                    status.set(message)
                    return
                else:
                    installed = True
                    running = False
                    win.destroy()
                    return
        except queue.Empty:
            win.after(100, poll)

    def start():
        nonlocal running
        options = {name: values[name].get().strip() or None for name in mode_fields[choice.get()]}
        if not options[choice.get()]:
            status.set("Select the local source to continue.")
            return
        running = True
        busy(True)
        def worker():
            try:
                install_components(**options, progress=lambda msg: events.put(("status", msg)))
                events.put(("done", ""))
            except Exception as exc:
                events.put(("error", str(exc)))
        threading.Thread(target=worker, name="Classic component setup", daemon=True).start()
        win.after(75, poll)

    close_button = ttk.Button(buttons, text="Close", command=close)
    close_button.pack(side="left", padx=6)
    install_button = ttk.Button(buttons, text="Install components", command=start)
    install_button.pack(side="left")
    show_fields()
    win.protocol("WM_DELETE_WINDOW", close)
    win.grab_set()
    root.wait_window(win)
    # Tcl variables must be finalized on the Tk thread; a later import worker
    # could otherwise collect a callback cycle left by a closed setup window.
    values.clear()
    choice = description = status = None
    return installed or components_ready()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--classic-exe", type=Path, help="private Classic 1.0 GUI executable")
    source.add_argument("--prepared", type=Path, help="previously prepared local component directory")
    source.add_argument("--upstream-engine", type=Path, help="official v1.0 Windows x64 upstream engine")
    parser.add_argument("--capture", type=Path, help="matching 640x480 board capture")
    parser.add_argument("--title", type=Path, help="full DOS title screenshot or matching Classic startup PNG")
    alternate = parser.add_mutually_exclusive_group()
    alternate.add_argument("--variants", type=Path, help="folder containing the four alternate-square king/queen PNG tiles")
    alternate.add_argument("--alternate-board", type=Path, help="matching board with white Kd1/Qe1 and black Kd8/Qe8")
    parser.add_argument("--super-archive", type=Path, help="cached pinned Super source ZIP")
    parser.add_argument("--zig-archive", type=Path, help="cached pinned Windows x64 Zig compiler ZIP")
    parser.add_argument("--output", type=Path, help="dedicated component directory")
    parser.add_argument("--log", type=Path, help="append UTF-8 progress and errors to this file, including from the windowed EXE")
    args = vars(parser.parse_args(argv))
    log_path = args.pop("log")
    log = None
    def report(message, *, error=False):
        if log:
            print(message, file=log, flush=True)
        stream = sys.stderr if error else sys.stdout
        if stream:
            try:
                text = str(message)
                if stream.encoding:
                    text = text.encode(stream.encoding, "backslashreplace").decode(stream.encoding)
                print(text, file=stream, flush=True)
            except (OSError, ValueError):
                # A closed output pipe cannot change the component installation.
                pass
    try:
        if log_path:
            log = log_path.open("a", encoding="utf-8")
        output = install_components(**args, progress=report)
        report(str(output))
        return 0
    except Exception as exc:
        report(f"Component setup failed: {exc}", error=True)
        return 1
    finally:
        if log:
            log.close()


if __name__ == "__main__":
    raise SystemExit(main())
