"""Opening-choice regressions using the embedded Super engine and disposable profiles."""
from collections import Counter, defaultdict
import unittest
from unittest.mock import patch

import chess

from engine_bridge import EngineBridge
import review_runtime_tests as runtime
from screen import MENU_NAMES


class SelfPlayOpenings(unittest.TestCase):
    # Share the headless runtime harness without rerunning its unrelated test cases.
    setUp = runtime.RuntimeChecks.setUp
    open_app = runtime.RuntimeChecks.open_app
    wait_engine = runtime.RuntimeChecks.wait_engine
    drain_idles = runtime.RuntimeChecks.drain_idles

    def open_engine(self):
        bridge = EngineBridge(trace=True)
        self.addCleanup(bridge.close)
        app = self.open_app(bridge)
        app.prefs.update(sound=False, level="Fixed depth", depth=3)
        self.wait_engine(app, lambda: app.ready and bool(app.applied))
        app.dismiss_splash()
        return app

    def opening(self, app, plies):
        with patch("classic.messagebox.askyesnocancel", return_value=False):
            app.new_game()
        self.assertEqual(app.board.fen(), chess.STARTING_FEN)
        self.assertFalse(app.moves)
        with patch.object(app, "push", wraps=app.push) as pushed:
            app.self_play()
            self.wait_engine(app, lambda: app.cursor == plies)
            app.pause()
        reports = [call.kwargs["report"] for call in pushed.call_args_list]
        self.assertEqual(len(reports), plies)
        return tuple(app.moves), reports

    def test_tournament_rotates_roots_and_replies(self):
        """Twelve New Game starts alternate Tournament roots and vary their replies."""
        app = self.open_engine()
        self.assertTrue(app.prefs["vary_selfplay"])
        self.assertTrue(app.applied["OwnBook"])
        self.assertEqual((app.applied["Book"], app.prefs["engine"]["Seed"]), ("Tournament", -1))
        lines = [self.opening(app, 8)[0] for _ in range(12)]
        board = chess.Board()
        san = [board.variation_san(line) for line in lines]
        roots = [board.san(line[0]) for line in lines]
        self.assertEqual(Counter(roots), {"d4": 6, "e4": 6}, san)
        self.assertTrue(all(a != b for a, b in zip(roots, roots[1:])), san)
        replies = defaultdict(list)
        for first, second, *_ in lines:
            replies[first].append(second)
        for first, expected in (("d4", {"d5", "Nf6"}), ("e4", {"c5", "c6", "e5", "e6"})):
            position = chess.Board()
            root = position.push_san(first)
            visits = replies[root]
            self.assertEqual({position.san(reply) for reply in visits}, expected, san)
            self.assertTrue(all(a != b for a, b in zip(visits, visits[1:])), san)
        self.assertGreater(len(set(lines)), len({line[:2] for line in lines}), san)

    def test_variety_exhausts_all_eight_eligible_roots(self):
        """The first eight Variety starts include every eligible factory opening move."""
        app = self.open_engine()
        app.choose_book("Variety")
        self.wait_engine(app, lambda: not app.config_pending)
        board = chess.Board()
        roots = [board.san(self.opening(app, 2)[0][0]) for _ in range(8)]
        self.assertCountEqual(roots, ("d4", "e4", "b4", "f4", "Nf3", "c4", "b3", "g3"))

    def test_personal_forced_move(self):
        """A forced personal move keeps priority on repeated automatic starts."""
        app = self.open_engine()
        board = chess.Board()
        forced = board.parse_san("a3")
        app.library.grade_moves(app.active_book, [(board, forced)], 7)
        for _ in range(3):
            line, reports = self.opening(app, 2)
            self.assertEqual(line[0], forced)
            self.assertTrue(reports[0]["string"].lower().startswith("book move:"))

    def test_book_off_searches_with_real_super(self):
        """With the opening book off Super searches the starting position."""
        app = self.open_engine()
        app.engine_setting("OwnBook", False)
        self.wait_engine(app, lambda: not app.config_pending)
        line, reports = self.opening(app, 2)
        self.assertIn(line[0], chess.Board().legal_moves)
        for report in reports:
            self.assertGreater(report["nodes"], 0)
            self.assertIn("score", report)
        self.assertIn("go depth 3", app.bridge.trace)

    def test_fixed_seed_repeats_despite_automatic_history(self):
        """A fixed seed reproduces the same eight plies after automatic self-play."""
        app = self.open_engine()
        self.opening(app, 2)
        app.engine_setting("Seed", 42)
        self.wait_engine(app, lambda: not app.config_pending)
        lines = [self.opening(app, 8)[0] for _ in range(3)]
        self.assertEqual(len(set(lines)), 1, [chess.Board().variation_san(line) for line in lines])

    def test_history_survives_reopen(self):
        """A reopened profile remembers previous self-play choices at each prefix."""
        app = self.open_engine()
        first, _ = self.opening(app, 4)
        second, _ = self.opening(app, 4)
        third, _ = self.opening(app, 4)
        self.assertEqual(third[0], first[0])
        app.close()
        reopened = self.open_engine()
        self.assertEqual(tuple(reopened.moves), third)
        fourth, _ = self.opening(reopened, 4)
        self.assertEqual(fourth[0], second[0])
        self.assertNotEqual(fourth[1], second[1])

    def test_rotation_off_uses_factory_draw(self):
        """Disabling self-play variation returns factory choices to the embedded engine."""
        app = self.open_engine()
        menu = app.menus[MENU_NAMES.index("Book")]
        _, toggle, checked = next(item for item in menu if item[0] == "Vary self-play openings")
        self.assertTrue(checked())
        toggle()
        self.assertFalse(checked())
        _, reports = self.opening(app, 2)
        self.assertIn("go depth 3", app.bridge.trace)
        for report in reports:
            self.assertIn("original's opening book", report["string"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
