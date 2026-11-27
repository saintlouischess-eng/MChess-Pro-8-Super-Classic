"""Run local setup regressions. Set MCHESS_CLASSIC_TEST_LEGACY to test an owned GUI EXE."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from component_setup import commit_install, ensure_components, install_components, main as setup_cli
from provision_graphics import title_from_capture
from runtime_components import MANIFEST, components_ready, install_lock, previous_directory, recover_install


class SetupTests(unittest.TestCase):
    def test_console_encoding_and_disconnected_output_do_not_fail_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "René 李"
            log = Path(tmp) / "setup.log"
            def install(**options):
                options["progress"]("Checking…")
                return folder
            raw = io.BytesIO()
            console = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
            with patch("component_setup.install_components", install), patch("sys.stdout", console):
                self.assertEqual(setup_cli(["--prepared", str(folder)]), 0)
                self.assertEqual(setup_cli(["--prepared", str(folder), "--log", str(log)]), 0)
            self.assertIn(b"\\u674e", raw.getvalue())
            self.assertIn(str(folder), log.read_text(encoding="utf-8"))
            with patch("component_setup.install_components", install), patch("sys.stdout") as closed:
                closed.encoding = "utf-8"
                closed.write.side_effect = BrokenPipeError()
                self.assertEqual(setup_cli(["--prepared", str(folder)]), 0)

    @staticmethod
    def windows_error(number):
        exc = PermissionError(f"Injected Windows file error {number}")
        exc.winerror = number
        return exc

    def test_transient_backup_promotion_and_recovery_locks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage, target = root / "pack", root / "components"
            backup = previous_directory(target)
            stage.mkdir()
            target.mkdir()
            (stage / MANIFEST).write_text("new-generation")
            (target / MANIFEST).write_text("old-generation")
            rename = Path.rename
            faults = {target: 32, stage: 5}
            def sometimes_locked(path, destination):
                if path in faults:
                    raise self.windows_error(faults.pop(path))
                return rename(path, destination)
            with patch.object(Path, "rename", sometimes_locked), patch("runtime_components.time.sleep") as sleep:
                commit_install(stage, target)
                self.assertEqual((target / MANIFEST).read_text(), "new-generation")
                rename(target, backup)
                faults[backup] = 33
                recover_install(target)
                self.assertEqual((target / MANIFEST).read_text(), "new-generation")
                self.assertEqual(sleep.call_count, 3)

    def test_persistent_windows_lock_restores_prior_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage, target = root / "pack", root / "components"
            stage.mkdir()
            target.mkdir()
            (target / MANIFEST).write_text("old-generation")
            rename = Path.rename
            attempts = []
            def stage_locked(path, destination):
                if path == stage:
                    attempts.append(path)
                    raise self.windows_error(5)
                return rename(path, destination)
            with patch.object(Path, "rename", stage_locked), patch("runtime_components.time.sleep") as sleep:
                with self.assertRaises(PermissionError):
                    commit_install(stage, target)
            self.assertEqual(len(attempts), 7)
            self.assertAlmostEqual(sum(call.args[0] for call in sleep.call_args_list), 6)
            self.assertEqual((target / MANIFEST).read_text(), "old-generation")
            self.assertTrue(stage.exists())
            self.assertFalse(previous_directory(target).exists())

    def test_invalid_input_and_unrelated_files_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "components"
            target.mkdir()
            keep = target / "notes.txt"
            keep.write_text("my notes")
            with self.assertRaisesRegex(ValueError, "unrelated item"):
                install_components(target, prepared=root)
            with self.assertRaisesRegex(ValueError, "matching board"):
                install_components(target, upstream_engine=root / "engine.exe")
            self.assertEqual(keep.read_text(), "my notes")

    def test_concurrent_install_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "components"
            with install_lock(dest):
                with self.assertRaisesRegex(ValueError, "Another Classic"):
                    with install_lock(dest):
                        self.fail("Second setup acquired the same lock")

    def test_interrupted_promotion_restores_previous_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "stage"
            target = root / "components"
            stage.mkdir()
            target.mkdir()
            (target / MANIFEST).write_text("old-generation")
            rename = Path.rename
            def fail_stage(path, name):
                if path == stage:
                    raise PermissionError("injected sharing violation")
                return rename(path, name)
            with patch.object(Path, "rename", fail_stage), patch("runtime_components.time.sleep") as sleep:
                with self.assertRaises(PermissionError):
                    commit_install(stage, target)
                sleep.assert_not_called()
            self.assertEqual((target / MANIFEST).read_text(), "old-generation")
            self.assertFalse(previous_directory(target).exists())

    @unittest.skipUnless(os.environ.get("MCHESS_CLASSIC_TEST_LEGACY"), "requires a local private executable")
    def test_exact_legacy_prepared_repair_and_crash_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            direct = install_components(root / "direct", classic_exe=os.environ["MCHESS_CLASSIC_TEST_LEGACY"])
            copied = install_components(root / "copied", prepared=direct)
            self.assertTrue(components_ready(copied))
            self.assertEqual((copied / MANIFEST).read_bytes(), (direct / MANIFEST).read_bytes())
            copied.rename(previous_directory(copied))
            self.assertTrue(components_ready(copied))
            self.assertFalse(previous_directory(copied).exists())
            title = copied / "graphics/title.png"
            with Image.open(title) as source:
                changed = source.copy()
            reduced = root / "dos-title.png"
            changed.resize((367, 271), Image.Resampling.LANCZOS).save(reduced)
            recovered, description = title_from_capture(reduced, copied / "graphics/glyphs.json")
            self.assertIn("emblems", description)
            self.assertEqual(recovered.tobytes(), changed.tobytes())
            changed.putpixel((0, 0), (123, 45, 67))
            changed.save(title)
            self.assertFalse(components_ready(copied))
            with self.assertRaisesRegex(ValueError, "verified Classic pixels"):
                install_components(direct, prepared=copied)
            self.assertTrue(components_ready(direct))
            install_components(copied, prepared=direct)
            self.assertTrue(components_ready(copied))
            self.assertEqual(json.loads((copied / MANIFEST).read_text())["version"], "1.0")

    @unittest.skipUnless(os.environ.get("MCHESS_CLASSIC_TEST_LEGACY"), "requires a local private executable")
    def test_gui_private_import_and_cancel(self):
        import tkinter as tk
        from tkinter import ttk

        def widgets(widget):
            for child in widget.winfo_children():
                yield child
                yield from widgets(child)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"MCHESS_CLASSIC_COMPONENTS": str(Path(tmp) / "René 李" / "installed")}):
            root = tk.Tk()
            root.withdraw()
            try:
                def act(label):
                    if label == "Install components":
                        entry = next(w for w in widgets(root) if isinstance(w, ttk.Entry))
                        entry.insert(0, os.environ["MCHESS_CLASSIC_TEST_LEGACY"])
                    next(w for w in widgets(root) if isinstance(w, ttk.Button) and w.cget("text") == label).invoke()
                root.after(100, lambda: act("Close"))
                self.assertFalse(ensure_components(root))
                root.after(100, lambda: act("Install components"))
                # Avoid stalling a diagnostic run if the worker returned an error.
                timeout = root.after(30000, lambda: act("Close"))
                self.assertTrue(ensure_components(root))
                root.after_cancel(timeout)
                self.assertTrue(ensure_components(root))
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
