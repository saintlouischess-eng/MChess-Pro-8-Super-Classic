"""Exercise Classic's shared position limits through real Tk controls in temporary profiles."""
from pathlib import Path
from queue import SimpleQueue
import tempfile
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import chess

from classic import Classic
from position_learning import PositionLearning
from review_display_tests import descendants
from review_position_store_tests import report
from screen import MENU_NAMES


class PositionLimitsGuiTests(unittest.TestCase):
    def setUp(self):
        profile = tempfile.TemporaryDirectory(prefix="classic-position-limits-")
        self.addCleanup(profile.cleanup)
        self.folder = Path(profile.name)
        root = tk.Tk()
        root.withdraw()
        self.tk_errors = []
        root.report_callback_exception = lambda _type, error, trace: self.tk_errors.append((error, trace))
        bridge = SimpleNamespace(events=SimpleQueue(), send=lambda *_: None, close=lambda: None)
        self.app = Classic(root, self.folder, bridge)
        self.addCleanup(self.app.close)
        self.app.showing_splash = False
        self.app.prefs["sound"] = False
        self.app.monitor()
        self.app.enter(self.app.board.parse_san("d4"))
        self.game = self.game_state()

    def tearDown(self):
        if self.tk_errors:
            error, trace = self.tk_errors[0]
            raise error.with_traceback(trace)

    def game_state(self):
        return self.app.cursor, self.app.board.fen(), self.app.pgn()

    def invoke_settings(self, label):
        self.app.menu = MENU_NAMES.index("Settings")
        labels = [item[0] for item in self.app.menus[self.app.menu]]
        self.app.invoke(labels.index(label))

    def button(self, dialog, label):
        matches = [w for w in descendants(dialog)
                   if isinstance(w, ttk.Button) and w.cget("text") == label]
        self.assertEqual(len(matches), 1, f"Expected one {label!r} button in {dialog.title()}")
        return matches[0]

    def edit_fields(self, dialog, active, saved):
        fields = [w for w in descendants(dialog) if isinstance(w, (ttk.Entry, tk.Entry))]
        self.assertEqual(len(fields), 2)
        for widget, value in zip(fields, (active, saved)):
            widget.delete(0, tk.END)
            widget.insert(0, str(value))

    def seed(self):
        # Three White observations and one Black observation, each from a real position.
        for index, sequence in enumerate(((), ("e4", "e5"), ("d4", "d5"), ("e4",))):
            board = chess.Board()
            for san in sequence:
                board.push_san(san)
            move = board.parse_san("Nf3" if board.turn else "Nf6")
            self.assertTrue(self.app.experience.record(
                f"game-{index}", board, move, report(board, move), previous_cp=80))

    def evidence_state(self):
        store = self.app.experience
        return [(dict(row), [dict(sample) for sample in store.evidence(row["id"])])
                for row in store.history()]

    def field_values(self, dialog):
        return [w.get() for w in descendants(dialog) if isinstance(w, (ttk.Entry, tk.Entry))]

    def labels(self, dialog):
        return " ".join(str(w.cget("text")) for w in descendants(dialog) if isinstance(w, ttk.Label))

    def persisted_limits(self):
        reopened = PositionLearning(self.folder)
        try:
            self.assertFalse(reopened.unavailable, reopened.unavailable)
            stats = reopened.stats()
            return stats["capacity"], stats["saved_capacity"]
        finally:
            reopened.close()

    def open_limits(self, interact):
        def use_dialog(parent, dialog, focus):
            self.assertIs(parent, self.app.root)
            self.assertTrue(self.app.suspended)
            try:
                interact(dialog)
            finally:
                if dialog.winfo_exists():
                    dialog.destroy()

        with patch("position_window.show", side_effect=use_dialog) as shown:
            self.invoke_settings("Position memory limits...")
        shown.assert_called_once()
        self.assertEqual(self.game_state(), self.game)

    def test_settings_and_viewer_share_the_persistent_limits(self):
        self.seed()

        def choose_legacy(dialog):
            self.assertEqual(self.field_values(dialog), ["4096", "0"])
            summary = self.labels(dialog)
            self.assertIn("White: 3 active of 3 saved", summary)
            self.assertIn("Black: 1 active of 1 saved", summary)
            file_mib = self.app.experience.path.stat().st_size / 1048576
            self.assertIn(f"Main database file: {file_mib:,.2f} MiB", summary)
            self.button(dialog, "DOS 256").invoke()
            self.assertEqual(self.field_values(dialog), ["256", "0"])
            self.button(dialog, "Save").invoke()

        self.open_limits(choose_legacy)
        self.assertEqual(self.persisted_limits(), (256, 0))

        def use_viewer(parent, dialog, focus):
            if isinstance(focus, ttk.Treeview):
                self.assertIs(parent, self.app.root)
                self.assertEqual(len(focus.get_children()), 4)
                before = self.labels(dialog)
                self.assertIn("White 3 / 256 active", before)
                self.assertIn("Black 1 / 256 active", before)
                self.assertIn("4 saved positions", before)
                self.button(dialog, "Limits...").invoke()
                after = self.labels(dialog)
                self.assertIn("White 3 / 8,192 active", after)
                self.assertIn("Black 1 / 8,192 active", after)
                dialog.destroy()
            else:
                self.assertIsInstance(parent, tk.Toplevel)
                self.assertTrue(self.app.suspended)
                self.assertEqual(self.field_values(dialog), ["256", "0"])
                self.button(dialog, "Default 4,096").invoke()
                self.assertEqual(self.field_values(dialog), ["4096", "0"])
                self.edit_fields(dialog, 8192, 0)
                self.button(dialog, "Save").invoke()

        with patch("position_window.show", side_effect=use_viewer) as shown:
            self.invoke_settings("Learned positions...")
        self.assertEqual(shown.call_count, 2)
        self.assertEqual(self.persisted_limits(), (8192, 0))
        self.assertEqual(self.game_state(), self.game)

    def test_cancel_invalid_and_declined_pruning_preserve_all_evidence(self):
        self.seed()
        before = self.evidence_state()
        initial_limits = self.persisted_limits()

        def dismiss(dialog):
            self.edit_fields(dialog, 2, 2)
            self.button(dialog, "Cancel").invoke()

        self.open_limits(dismiss)
        self.assertEqual(self.persisted_limits(), initial_limits)
        self.assertEqual(self.evidence_state(), before)

        def refuse(dialog):
            for active, saved, message in ((0, 0, "Active capacity"), (65537, 0, "Active capacity"),
                                           (4, 3, "Saved capacity"), ("xyz", 0, "whole numbers"),
                                           (1, "1,5", "whole numbers"), ("3,,0", 0, "whole numbers")):
                with self.subTest(active=active, saved=saved):
                    self.edit_fields(dialog, active, saved)
                    self.button(dialog, "Save").invoke()
                    self.assertTrue(dialog.winfo_exists())
                    self.assertIn(message, self.labels(dialog))
                    self.assertEqual(self.persisted_limits(), initial_limits)
                    self.assertEqual(self.evidence_state(), before)
                    confirmation.assert_not_called()
            self.edit_fields(dialog, 1, 1)
            self.button(dialog, "Save").invoke()
            confirmation.assert_called_once()
            self.assertIn("2 White and 0 Black", confirmation.call_args.args[1])
            self.assertIn("search histories", confirmation.call_args.args[1])
            self.assertEqual(confirmation.call_args.kwargs["default"], "no")

        with patch("tkinter.messagebox.askyesno", return_value=False) as confirmation:
            self.open_limits(refuse)
        self.assertEqual(self.persisted_limits(), initial_limits)
        self.assertEqual(self.evidence_state(), before)

    def test_archive_only_resize_and_confirmed_retention(self):
        self.seed()
        self.app.ready = True

        def archive(dialog):
            self.edit_fields(dialog, 1, 0)
            self.button(dialog, "Save").invoke()

        with patch("tkinter.messagebox.askyesno") as confirmation, patch.object(self.app.bridge, "send") as send:
            self.open_limits(archive)
        confirmation.assert_not_called()
        commands = [call.args for call in send.call_args_list if call.args[0] == "configure"]
        self.assertEqual(len(commands), 1)
        self.assertEqual(set(commands[0][-1]), set(self.app.experience.hints()))
        self.assertEqual(len(self.app.experience.hints()), 2)
        stats = self.app.experience.stats()
        self.assertEqual((stats["white_active"], stats["black_active"], stats["retired"]), (1, 1, 2))
        self.assertEqual((stats["total"], stats["samples"], stats["pruned"]), (4, 4, 0))

        def prune(dialog):
            self.edit_fields(dialog, 1, 1)
            self.button(dialog, "Save").invoke()

        with patch("tkinter.messagebox.askyesno", return_value=True) as confirmation:
            self.open_limits(prune)
            confirmation.assert_called_once()
        self.assertEqual(self.persisted_limits(), (1, 1))
        stats = self.app.experience.stats()
        self.assertEqual((stats["white_active"], stats["black_active"], stats["retired"]), (1, 1, 0))
        self.assertEqual((stats["total"], stats["samples"], stats["pruned"]), (2, 2, 2))

    def test_other_window_changes_which_positions_would_be_deleted(self):
        self.seed()
        other = PositionLearning(self.folder)
        self.addCleanup(other.close)
        saved_limits = self.persisted_limits()

        def confirm(*_args, **_kwargs):
            # The new observation changes the pruning order while the question is open.
            # The number of positions that would be removed stays the same.
            board = chess.Board()
            move = board.parse_san("Nf3")
            self.assertTrue(other.record("another window", board, move, report(board, move, depth=8)))
            return True

        def try_pruning(dialog):
            self.edit_fields(dialog, 1, 1)
            self.button(dialog, "Save").invoke()
            self.assertTrue(dialog.winfo_exists())
            self.assertIn("changed", self.labels(dialog).lower())

        with patch("tkinter.messagebox.askyesno", side_effect=confirm) as confirmation:
            self.open_limits(try_pruning)
            confirmation.assert_called_once()
        self.assertEqual(self.persisted_limits(), saved_limits)
        stats = self.app.experience.stats()
        self.assertEqual((stats["total"], stats["samples"], stats["pruned"]), (4, 5, 0))

    def test_stale_dialog_adopts_another_windows_unlimited_retention(self):
        self.seed()
        self.assertTrue(self.app.experience.set_limits(2, 3))
        other = PositionLearning(self.folder)
        self.addCleanup(other.close)

        def change_active_only(dialog):
            self.assertEqual(self.field_values(dialog), ["2", "3"])
            self.assertTrue(other.set_limits(2, 0))
            before_save = self.evidence_state()
            active, = [w for w in descendants(dialog) if isinstance(w, ttk.Spinbox)]
            active.set("3")
            save = self.button(dialog, "Save")
            save.invoke()
            self.assertTrue(dialog.winfo_exists())
            self.assertIn("another window", self.labels(dialog).lower())
            self.assertEqual(self.field_values(dialog), ["3", "0"])
            self.assertEqual(self.persisted_limits(), (2, 0))
            self.assertEqual(self.evidence_state(), before_save)
            save.invoke()
            self.assertFalse(dialog.winfo_exists())

        with patch("tkinter.messagebox.askyesno") as confirmation:
            self.open_limits(change_active_only)
        confirmation.assert_not_called()
        self.assertEqual(self.persisted_limits(), (3, 0))
        stats = self.app.experience.stats()
        self.assertEqual((stats["active"], stats["total"], stats["samples"], stats["pruned"]), (4, 4, 4, 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)

