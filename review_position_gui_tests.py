"""Exercise position learning through the Classic menus, dialog and UCI bridge."""
import io
import tempfile
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

import chess
import chess.engine
import chess.pgn

from classic import Classic
from engine_bridge import EngineBridge
from review_display_tests import descendants
from screen import MENU_NAMES


class PositionGuiTests(unittest.TestCase):
    def setUp(self):
        profile = tempfile.TemporaryDirectory(prefix="mcp8-position-gui-")
        self.addCleanup(profile.cleanup)
        root = tk.Tk()
        root.withdraw()
        bridge = EngineBridge(trace=True)
        self.addCleanup(bridge.close)
        self.app = Classic(root, profile.name, bridge)
        self.addCleanup(self.app.close)
        self.app.prefs.update(sound=False, seconds=1)
        self.app.monitor()
        self.app.dismiss_splash()
        self.wait_until(lambda: self.app.ready and not self.app.config_pending)

    def wait_until(self, predicate):
        deadline = time.monotonic() + 25
        while not predicate():
            self.app.root.update()
            if self.app.failure:
                self.fail(self.app.failure)
            if time.monotonic() >= deadline:
                self.fail(f"Timed out in {self.app.mode}, job={self.app.job}, "
                          f"commands={list(self.app.bridge.trace)[-8:]}")
            time.sleep(.01)

    def menu_item(self, menu, label):
        app = self.app
        app.menu = MENU_NAMES.index(menu)
        choices = app.menus[app.menu]
        row, = [i for i, item in enumerate(choices) if item[0] == label]
        app.invoke(row)

    def seed_position(self):
        app = self.app
        move = app.board.parse_san("Nf3")
        sample = dict(depth=6, nodes=1234, pv=[move], raw_score=40,
                      score=chess.engine.PovScore(chess.engine.Cp(20), app.board.turn))
        self.assertTrue(app.experience.record("first game", app.board, move, sample, 85, 170))
        return app.experience.hints()

    def test_learned_positions_dialog_and_independent_switches(self):
        """Learned-position controls change the native cache while preserving the displayed game."""
        app = self.app
        for san in ("e4", "e5"):
            app.enter(app.board.parse_san(san))
        saved_game = (app.cursor, app.board.fen(), app.pgn())
        hints = self.seed_position()
        self.assertEqual(len(hints), 1)

        def inspect(parent, dialog, tree):
            try:
                self.assertIsInstance(tree, ttk.Treeview)
                item, = tree.get_children()
                self.assertEqual(tree.set(item, "move"), "Nf3")
                self.assertEqual(tree.set(item, "state"), "Active")
                for label, state, expected in (("Disable entry", "Disabled", []),
                                               ("Enable entry", "Active", hints)):
                    button, = [w for w in descendants(dialog)
                               if isinstance(w, ttk.Button) and w.cget("text") == label]
                    self.assertFalse(button.instate(("disabled",)))
                    button.invoke()
                    self.assertEqual(tree.set(item, "state"), state)
                    self.assertEqual(app.experience.hints(), expected)
                    self.assertEqual((app.cursor, app.board.fen(), app.pgn()), saved_game)
            finally:
                dialog.destroy()

        with patch("position_window.show", side_effect=inspect) as displayed:
            self.menu_item("Settings", "Learned positions...")
        displayed.assert_called_once()
        self.assertTrue(app.prefs["learning"])
        self.menu_item("Book", "Book learning")
        self.assertFalse(app.prefs["learning"])
        self.assertEqual(list(app.position_hints()), hints)

        for enabled in (True, False, True):
            if app.prefs["position_learning"] != enabled:
                self.menu_item("Settings", "Position learning")
                self.wait_until(lambda: not app.config_pending)
            self.assertEqual(bool(app.position_hints()), enabled)
            self.assertFalse(app.prefs["learning"])
            app.position_usage = {}
            self.menu_item("Analysis", "Hint   F4")
            self.wait_until(lambda: app.job is None and app.notice.startswith("Hint:"))
            self.assertEqual(app.position_usage["entries"], int(enabled))
            self.assertEqual(app.position_usage["root_hits"], int(enabled))
            self.assertEqual((app.cursor, app.board.fen(), app.pgn()), saved_game)
        self.assertEqual(app.experience.history()[0]["samples"], 1)

    def test_import_analysis_and_hint_do_not_collect_game_evidence(self):
        """Imported annotations, live analysis and searched hints never teach game positions."""
        app = self.app
        game = chess.pgn.read_game(io.StringIO(
            "1. e4 {[%eval 3.25,12]} e5 {[%eval -2.12,11]} 2. Nf3 {[%eval -4.50,14]} *"))
        with patch.object(app.experience, "record", wraps=app.experience.record) as writes:
            app.load_doc(game)
            self.assertEqual(app.position_trace, [None] * 3)
            initial = (app.board.fen(), app.cursor, app.pgn())
            self.menu_item("Analysis", "Hint   F4")
            self.wait_until(lambda: app.job is None and app.notice.startswith("Hint:"))
            self.assertGreater(app.info["nodes"], 0)
            self.menu_item("Analysis", "Analyze position   F6")
            self.wait_until(lambda: app.info.get("depth", 0) >= 4 and app.info.get("nodes", 0) > 0)
            self.menu_item("Analysis", "Stop analysis")
            self.assertEqual((app.board.fen(), app.cursor, app.pgn()), initial)
            self.assertEqual(app.position_trace, [None] * 3)
            writes.assert_not_called()
        self.assertEqual(app.experience.history(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
