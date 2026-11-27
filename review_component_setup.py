"""Run local setup regressions. Set MCHESS_CLASSIC_TEST_LEGACY to test an owned GUI EXE."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from component_setup import commit_install, ensure_components, install_components
from provision_graphics import title_from_capture
from runtime_components import MANIFEST, components_ready, install_lock, previous_directory


class SetupTests(unittest.TestCase):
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
            with patch.object(Path, "rename", fail_stage), self.assertRaises(PermissionError):
                commit_install(stage, target)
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
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"MCHESS_CLASSIC_COMPONENTS": str(Path(tmp) / "installed")}):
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
