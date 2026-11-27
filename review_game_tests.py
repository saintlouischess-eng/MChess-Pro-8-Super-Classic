"""Game record regressions, using an isolated profile and no engine or display."""
import copy
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import chess
import chess.pgn

from classic import Classic, DEFAULTS, TITLE
from opening_rotation import RecentOpenings


def game_from(text):
    game = chess.pgn.read_game(io.StringIO(text))
    assert game is not None and not game.errors
    return game


class GameRecords(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.app = self.new_app()

    def new_app(self):
        app = Classic.__new__(Classic)
        app.root = Mock()
        app.bridge = Mock()
        app.folder = self.folder
        app.prefs = copy.deepcopy(DEFAULTS)
        app.prefs.update(sound=False, learning=False, player="Mark")
        app.eco = {}
        app.token = app.game_id = 0
        app.recent_openings=RecentOpenings()
        app.mode, app.human = "Play", chess.WHITE
        app.suspended = app.closed = app.paused = app.ready = False
        app.protect_recovery = False
        app.protect_settings = False
        app.suite = None
        app.showing_splash = False
        app.failure = ""
        app.reset_board(chess.Board())
        return app

    def moves(self, text):
        for san in text.split():
            self.assertTrue(self.app.push(self.app.board.parse_san(san)), san)

    def assert_record(self, app, result, names):
        game = game_from(app.pgn())
        self.assertEqual(game.headers["Result"], result)
        self.assertEqual((game.headers["White"], game.headers["Black"]), names)
        self.assertEqual(list(game.mainline_moves()), app.moves)
        return game

    def test_local_players_after_new_game_and_side_change(self):
        self.app.new_game()
        self.app.play_as(chess.BLACK)
        self.moves("e4 e5")
        self.assert_record(self.app, "*", (TITLE, "Mark"))
        self.app.monitor()
        self.assertEqual(self.app.side_name(chess.WHITE), "M-CHESS 8")
        self.assert_record(self.app, "*", (TITLE, "Mark"))
        self.app.autosave()
        reopened = self.new_app()
        reopened.restore_session()
        reopened.self_play()
        self.assert_record(reopened, "*", (TITLE, TITLE))

    def test_resignation_survives_review_export_and_restart(self):
        self.moves("e4 e5")
        with patch("classic.messagebox.askyesno", return_value=True):
            self.app.resign()
        result = tuple(self.app.end_result)
        self.app.navigate(-1)
        self.assertIsNone(self.app.end_result)
        game = self.assert_record(self.app, "0-1", ("Mark", TITLE))
        self.app.autosave()
        restarted = self.new_app()
        restarted.restore_session()
        self.assertEqual(restarted.cursor, 1)
        self.assertIsNone(restarted.end_result)
        restarted.navigate(1)
        self.assertEqual(tuple(restarted.end_result), result)
        self.app.load_doc(game)
        self.assertEqual(tuple(self.app.end_result), result)

    def test_flag_keeps_result_and_endpoint_clock(self):
        self.moves("e4")
        self.app.clocks = [0.0, 202.5]
        self.app.elapsed = [61.0, 4.5]
        self.app.flag()
        result = tuple(self.app.end_result)
        self.app.navigate(-1)
        self.app.navigate(1)
        self.assertEqual(tuple(self.app.end_result), result)
        self.assertEqual(self.app.clocks, [0.0, 202.5])
        self.assertEqual(self.app.elapsed, [61.0, 4.5])
        self.app.autosave()
        restarted = self.new_app()
        restarted.restore_session()
        self.assertEqual(tuple(restarted.end_result), result)

    def test_reentering_original_move_does_not_resurrect_tail(self):
        doc = game_from('[White "Alice"]\n[Black "Bob"]\n[Result "1-0"]\n\n'
                        '1. e4 {First} (1. d4 d5) e5 $1 2. Nf3 Nc6 1-0')
        self.app.load_doc(doc)
        self.app.navigate(-3)
        with patch("classic.messagebox.askyesno", return_value=True):
            self.app.enter(self.app.board.parse_san("e5"))
        game = self.assert_record(self.app, "*", ("Alice", "Bob"))
        self.assertEqual(game.next().comment, "First")
        self.assertEqual(game.next().next().nags, {1})
        self.assertEqual(len(game.variations), 2)
        self.assertEqual(game.variations[1].next().san(), "d5")
        restarted = self.new_app()
        restarted.restore_session()
        self.assertEqual(restarted.moves, self.app.moves)
        self.assertEqual(restarted.cursor, 2)

    def test_repetition_finishes_after_third_occurrence(self):
        self.moves("Nf3 Nf6 Ng1 Ng8 Nf3 Nf6 Ng1")
        self.assertIsNone(self.app.end_result)
        self.moves("Ng8")
        self.assertEqual(self.app.end_result[0], "1/2-1/2")

    def test_imported_clock_and_elapsed_annotations_follow_navigation(self):
        game = game_from('1. e4 {[%clk 0:04:59] [%emt 0:00:01]} '
                         'e5 {reply [%clk 0:04:56] [%emt 0:00:04]} *')
        self.app.load_doc(game)
        self.assertEqual(self.app.clocks, [296, 299])
        self.assertEqual(self.app.elapsed, [4, 1])
        self.app.navigate(-1)
        self.assertEqual(self.app.clocks, [300, 299])
        self.assertEqual(self.app.elapsed, [0, 1])
        exported = self.assert_record(self.app, "*", ("?", "?"))
        self.assertEqual(exported.end().comment, game.end().comment)

    def test_invalid_mainline_or_contradictory_result_keeps_open_game(self):
        self.moves("d4")
        original = self.app.pgn()
        for raw in ("1. -- *", '[Result "1-0"]\n\n1. f3 e5 2. g4 Qh4# 1-0'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.app.load_doc(game_from(raw))
            self.assertEqual(self.app.pgn(), original)

    def test_import_keeps_unclaimed_repetition_with_a_decisive_result(self):
        self.app.load_doc(game_from('[Result "1-0"]\n\n1. Nf3 Nf6 2. Ng1 Ng8 '
                                    '3. Nf3 Nf6 4. Ng1 Ng8 1-0'))
        self.assertEqual(self.app.end_result[0], "1-0")

    def test_imported_unclaimed_draws_stay_unfinished_in_monitor(self):
        for raw in ('1. Nf3 Nf6 2. Ng1 Ng8 3. Nf3 Nf6 4. Ng1 Ng8 *',
                    '[FEN "4k2r/8/8/8/8/8/8/R3K3 w Qk - 100 60"]\n[SetUp "1"]\n\n*'):
            self.app.load_doc(game_from(raw))
            self.assertIsNone(self.app.end_result)
            self.assertFalse(self.app.detect_end())
            self.assertEqual(game_from(self.app.pgn()).headers["Result"],"*")
            self.app.autosave()
            resumed=self.new_app();resumed.restore_session()
            self.assertIsNone(resumed.end_result)

    def test_flag_before_next_branch_move_ends_the_reviewed_position(self):
        self.moves("d4 d5 c4")
        self.app.navigate(-2)
        self.app.prefs["level"] = "Game clock"
        self.app.clocks[chess.BLACK] = 0
        self.assertFalse(self.app.push(self.app.board.parse_san("Nf6")))
        self.assertEqual(len(self.app.moves), 1)
        game = self.assert_record(self.app, "1-0", ("Mark", TITLE))
        self.assertEqual(game.headers["Termination"], "time forfeit")

    def test_review_does_not_rewrite_previous_clock_settings(self):
        self.app.prefs["level"] = "Game clock"
        self.moves("d4")
        self.app.clocks[chess.BLACK] = 280
        self.moves("d5")
        history = copy.deepcopy(self.app.clock_history)
        with patch("classic.fields", return_value={"minutes": 2, "increment": 0}):
            self.app.level_dialog("Game clock")
        self.assertEqual(self.app.clock_history[:-1], history[:-1])
        self.assertEqual(self.app.clock_history[-1], [120.0, 120.0])

    def test_halfmove_rule_waits_for_the_actual_move(self):
        self.app.reset_board(chess.Board("4k3/8/8/8/8/8/8/R3K3 w - - 99 51"))
        self.assertFalse(self.app.detect_end())
        self.moves("Ra2")
        self.assertEqual(self.app.end_result[0], "1/2-1/2")

    def test_saving_cannot_erase_an_existing_collection(self):
        collection = self.folder / "two.pgn"
        original = b'[Event "One"]\n\n1. e4 *\n\n[Event "Two"]\n\n1. d4 *\n'
        collection.write_bytes(original)
        output = self.folder / "one.pgn"
        with patch("classic.filedialog.asksaveasfilename", side_effect=[str(collection), str(output)]), \
             patch("classic.messagebox.showwarning"):
            self.assertTrue(self.app.save_pgn())
        self.assertEqual(collection.read_bytes(), original)
        self.assertEqual(game_from(output.read_text(encoding="utf-8")).headers["White"], "Mark")


if __name__ == "__main__":
    unittest.main()
