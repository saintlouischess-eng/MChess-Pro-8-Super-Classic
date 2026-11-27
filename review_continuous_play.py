"""Continuous self-play PGN, recovery and live Windows event-loop regressions."""
import io
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import chess
import chess.pgn

from classic import Classic
import review_game_tests


class ContinuousSelfPlay(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="classic-continuous-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def new_model(self):
        return review_game_tests.GameRecords.new_app(self)

    def pgn_files(self):
        return sorted((self.folder / "self-play-games").glob("*.pgn"))

    @staticmethod
    def mate(app):
        for san in ("f3", "e5", "g4", "Qh4#"):
            app.push(app.board.parse_san(san))

    def test_single_game_stays_on_result_and_continuous_can_be_stopped(self):
        app = self.new_model()
        self.assertFalse(app.continuous_selfplay)
        app.self_play()
        self.mate(app)
        self.assertEqual(app.end_result[0], "0-1")
        self.assertIsNone(app.next_selfplay_at)
        self.assertFalse(self.pgn_files())
        with patch("classic.messagebox.askyesnocancel", return_value=False):
            app.toggle_continuous_selfplay()
        app.self_play()
        self.assertEqual(app.mode, "Self play")
        self.assertFalse(app.continuous_selfplay)
        self.mate(app)
        self.assertFalse(self.pgn_files())

    def test_archived_game_survives_restart_and_conflicting_file(self):
        app = self.new_model()
        app.toggle_continuous_selfplay()
        self.mate(app)
        paths = self.pgn_files()
        self.assertEqual(len(paths), 1)
        saved = paths[0].read_bytes()
        recovered = self.new_model()
        recovered.restore_session()
        self.assertTrue(recovered.paused)
        self.assertTrue(recovered.continuous_selfplay)
        self.assertEqual(recovered.game_key, app.game_key)
        self.assertIsNone(recovered.next_selfplay_at)
        recovered.paused = False
        recovered.prepare_next_selfplay()
        self.assertIsNotNone(recovered.next_selfplay_at)
        self.assertEqual(self.pgn_files(), paths)
        self.assertEqual(paths[0].read_bytes(), saved)
        paths[0].write_bytes(b"pre-existing game")
        recovered.next_selfplay_at = None
        recovered.prepare_next_selfplay()
        self.assertTrue(recovered.paused)
        self.assertIsNone(recovered.next_selfplay_at)
        self.assertEqual(paths[0].read_bytes(), b"pre-existing game")

    def test_failed_write_keeps_flagged_game_for_retry(self):
        app = self.new_model()
        app.toggle_continuous_selfplay()
        app.push(app.board.parse_san("e4"))
        with patch.object(app, "archive_selfplay", side_effect=OSError("disk full")):
            app.flag()
        self.assertTrue(app.paused)
        self.assertIsNone(app.next_selfplay_at)
        self.assertEqual(app.end_result[0], "1-0")
        app.paused = False
        app.prepare_next_selfplay()
        doc = chess.pgn.read_game(io.StringIO(self.pgn_files()[0].read_text(encoding="utf-8")))
        self.assertEqual(doc.headers["Termination"], "time forfeit")
        self.assertEqual(doc.headers["Result"], "1-0")

    def test_live_mate_advances_to_varied_opening_and_stops(self):
        """Drive Tk's real timer and engine, including the inter-game pause and stop."""
        root = tk.Tk()
        root.withdraw()
        app = Classic(root, self.folder)
        self.addCleanup(app.close)
        app.prefs.update(sound=False, level="Fixed depth", depth=3)

        def wait(predicate, timeout=12):
            deadline = time.monotonic() + timeout
            while not predicate():
                self.assertLess(time.monotonic(), deadline, (app.mode, app.failure, app.notice))
                root.update()
                time.sleep(0.01)

        wait(lambda: bool(app.applied))
        self.assertTrue(app.showing_splash)
        app.load_position(chess.Board("7k/5Q2/6K1/8/8/8/8/8 w - - 0 1"))
        old_key = app.game_key
        app.recent_openings.remember("previous-opening", ("e2e4",))
        toggle = next(action for name, action, _ in app.menus[0] if name == "Continuous self play")
        toggle()
        self.assertIsNone(app.job)
        self.assertEqual(app.cursor, 0)
        app.dismiss_splash()
        wait(lambda: app.end_result is not None)
        self.assertTrue(app.board.is_checkmate())
        self.assertEqual(len(self.pgn_files()), 1)
        stored = chess.pgn.read_game(io.StringIO(self.pgn_files()[0].read_text(encoding="utf-8")))
        self.assertTrue(stored.end().board().is_checkmate())
        self.assertEqual(stored.headers["Result"], "1-0")
        self.assertRegex(stored.headers["Date"], r"^\d{4}\.\d{2}\.\d{2}$")
        self.assertEqual(stored.headers["ClassicSelfPlayStartPly"], "0")
        app.pause()
        after_deadline = app.next_selfplay_at + 0.12
        wait(lambda: time.monotonic() > after_deadline)
        root.update()
        self.assertEqual(app.game_key, old_key)
        app.pause()
        wait(lambda: app.game_key != old_key and app.cursor >= 1)
        self.assertEqual(app.start.fen(), chess.STARTING_FEN)
        self.assertEqual(app.moves[0].uci(), "d2d4")
        self.assertEqual((app.prefs["level"], app.prefs["depth"]), ("Fixed depth", 3))
        # Exercise a second termination through the running clock and real timer.
        second_key = app.game_key
        app.prefs["level"] = "Game clock"
        app.freeze_clock()
        app.clocks[int(app.board.turn)] = 0
        app.clock_mark = time.monotonic()
        wait(lambda: app.end_result is not None)
        self.assertEqual(len(self.pgn_files()), 2)
        games = [chess.pgn.read_game(io.StringIO(p.read_text(encoding="utf-8"))) for p in self.pgn_files()]
        self.assertEqual(len({g.headers["ClassicGameId"] for g in games}), 2)
        self.assertTrue(any(g.headers.get("Termination") == "time forfeit" for g in games))
        wait(lambda: app.game_key != second_key and app.cursor >= 1)
        self.assertEqual(app.moves[0].uci(), "e2e4")
        toggle()
        stopped = (app.game_key, app.board.fen())
        after_stop = time.monotonic() + 0.25
        wait(lambda: time.monotonic() > after_stop)
        self.assertEqual((app.game_key, app.board.fen()), stopped)
        self.assertEqual(app.mode, "Monitor")
        self.assertFalse(app.continuous_selfplay)
        self.assertEqual(len(self.pgn_files()), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
