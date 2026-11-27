"""Check opening clock behavior with a controlled time source and temporary profiles."""
from queue import Queue
import json
import unittest
from unittest.mock import Mock, patch

import chess
import chess.engine

import review_runtime_tests as runtime


class FirstMoveClockTests(unittest.TestCase):
    open_app = runtime.RuntimeChecks.open_app

    def setUp(self):
        runtime.RuntimeChecks.setUp(self)
        timer = patch("classic.time")
        self.monotonic = timer.start().monotonic
        self.monotonic.return_value = 1000.
        self.addCleanup(timer.stop)

    def advance(self, seconds):
        self.monotonic.return_value += seconds

    def open_ready(self, level="Game clock"):
        app = self.open_app(Mock(events=Queue()))
        app.prefs.update(level=level, increment=2, sound=False)
        app.prefs["engine"]["OwnBook"] = False
        app.on_event(("ready", None, ("Test UCI", {})))
        app.on_event(("configured", app.config_id, app.settings()[0]))
        app.dismiss_splash()
        return app

    def engine_move(self, app, san):
        self.assertEqual(app.job, "play")
        move = app.board.parse_san(san)
        app.on_event(("best", app.token, chess.engine.PlayResult(move, None)))

    def test_human_can_wait_past_flag_and_illegal_entry_does_not_start_clock(self):
        app = self.open_ready()
        app.attempt(chess.E2, chess.E5)
        self.assertEqual(app.notice, "Illegal move")
        self.advance(600)
        with patch.object(app, "paint"):
            app.tick()
        self.assertIsNone(app.end_result)
        self.assertFalse(app.moves)
        self.assertEqual(app.time_left(), [300, 300])
        self.assertEqual(app.elapsed_now(), [0, 0])

        app.attempt(chess.E2, chess.E4)
        self.assertEqual(app.board.peek(), chess.Move.from_uci("e2e4"))
        self.assertEqual(app.clock_history[-1], [300, 302])
        self.assertEqual(app.elapsed_history[-1], [0, 0])
        self.advance(7)
        self.assertEqual(app.time_left(), [293, 302])
        self.assertEqual(app.elapsed_now(), [7, 0])
        self.engine_move(app, "e5")
        self.advance(3)
        self.assertEqual(app.time_left(), [295, 299])
        self.assertEqual(app.elapsed_now(), [7, 3])

    def check_engine_opening(self, app):
        command, _, board, limit, *_ = app.bridge.send.call_args.args
        self.assertEqual((command, board.fen()), ("play", chess.STARTING_FEN))
        self.assertEqual((limit.white_clock, limit.black_clock), (300, 300))
        self.advance(350)
        self.assertEqual(app.time_left(), [300, 300])
        self.assertEqual(app.elapsed_now(), [0, 0])
        self.engine_move(app, "d4")
        self.advance(6)
        self.assertEqual(app.time_left(), [294, 302])
        self.assertEqual(app.elapsed_now(), [6, 0])

    def test_play_black_requests_whites_opening_move(self):
        app = self.open_ready()
        app.play_as(chess.BLACK)
        self.check_engine_opening(app)
        self.assertIsNone(app.job)

    def test_self_play_requests_both_moves(self):
        app = self.open_ready()
        app.self_play()
        self.check_engine_opening(app)
        self.assertEqual(app.job, "play")

    def test_elapsed_display_starts_on_opponents_turn(self):
        app = self.open_ready("Fixed depth")
        self.advance(23)
        self.assertEqual(app.clock_label(chess.WHITE), "0:00:00")
        app.attempt(chess.D2, chess.D4)
        self.advance(5)
        self.assertEqual(app.clock_label(chess.BLACK), "0:00:05")
        self.assertEqual(app.clock_label(chess.WHITE), "0:00:00")

    def test_tournament_clock_can_flag_black_after_whites_free_opening_move(self):
        app = self.open_ready("Tournament clock")
        self.advance(400)
        app.attempt(chess.E2, chess.E4)
        self.assertEqual(app.time_left(), [300, 300])
        self.advance(301)
        with patch.object(app, "paint"):
            app.tick()
        self.assertEqual(app.end_result[0], "1-0")
        self.assertEqual(app.headers["Termination"], "time forfeit")
        self.assertEqual(app.time_left(), [0, 300])

    def test_new_game_and_recovered_game_resume_at_the_correct_ply(self):
        app = self.open_ready()
        app.attempt(chess.E2, chess.E4)
        self.advance(9)
        app.close()
        restored = self.open_ready()
        self.assertTrue(restored.paused)
        self.advance(100)
        self.assertEqual(restored.time_left(), [291, 302])
        restored.pause()
        self.advance(4)
        self.assertEqual(restored.time_left(), [287, 302])
        self.assertEqual(restored.elapsed_now(), [13, 0])

        with patch("classic.messagebox.askyesnocancel", return_value=False):
            restored.new_game()
        restored.pause()
        self.advance(11)
        restored.pause()
        self.advance(90)
        self.assertFalse(restored.moves)
        self.assertEqual(restored.time_left(), [300, 300])
        self.assertEqual(restored.elapsed_now(), [0, 0])
        restored.close()

        unplayed = self.open_ready()
        self.advance(19)
        self.assertEqual(unplayed.time_left(), [300, 300])
        self.assertEqual(unplayed.elapsed_now(), [0, 0])


    def test_recover_empty_game_previously_charged_idle_time(self):
        app=self.open_ready()
        app.close()
        path=self.folder/"session.json"
        saved=json.loads(path.read_text(encoding="utf-8"))
        saved.update(clocks=[300.,238.4],elapsed=[0.,61.6])
        path.write_text(json.dumps(saved),encoding="utf-8")
        reopened=self.open_ready()
        self.advance(20)
        self.assertEqual(reopened.clock_label(chess.WHITE),"0:05:00")
        self.assertEqual(reopened.elapsed_now(),[0.,0.])
        self.assertIsNone(reopened.clock_mark)


if __name__ == "__main__":
    unittest.main(verbosity=2)
