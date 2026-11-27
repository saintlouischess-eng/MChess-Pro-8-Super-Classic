"""Classic runtime regressions with temporary profiles and no visible windows."""
from collections import deque
import asyncio
import io
import csv
from copy import deepcopy
import json
from pathlib import Path
from queue import Empty
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import chess
import chess.engine
import chess.pgn

from classic import Classic, DEFAULTS
from engine_bridge import EngineBridge


class RuntimeChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="mcp8-runtime-")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.idles = deque()

    def open_app(self, bridge=None):
        root = Mock()
        root.winfo_screenwidth.return_value = 1280
        root.winfo_screenheight.return_value = 960
        root.after_idle.side_effect = self.idles.append
        with patch("classic.tk.Canvas"):
            app = Classic(root, self.folder, bridge or Mock())
        self.addCleanup(app.close)
        return app

    def drain_idles(self):
        for _ in range(100):
            if not self.idles:
                return
            self.idles.popleft()()
        self.fail("Idle callbacks continually rescheduled themselves")

    def test_considering_tracks_reported_candidate_and_clears_on_new_depth(self):
        app = self.open_app()
        candidate = chess.Move.from_uci("g1f3")
        planned = chess.Move.from_uci("e2e4")
        reply = chess.Move.from_uci("e7e5")
        def report(**data):
            app.on_event(("info", app.token, data))
        report(depth=5, pv=[planned, reply], nodes=1000, nps=20000)
        report(depth=5, currmove=candidate, currmovenumber=4, root_total=20)
        self.assertIn("( 4/20)", app.considering)
        self.assertTrue(app.considering.startswith("Ng1-f3"))
        self.assertEqual(app.planning, "e2-e4")
        self.assertEqual(app.counter_fields([]), ("NPS", "20,000"))
        report(depth=6, pv=[planned, reply])
        self.assertEqual(app.considering, "")
        report(depth=6, currmove=candidate, currmovenumber=1)
        self.assertEqual(app.considering, "Ng1-f3")
        report(depth=6, currmove=candidate, currmovenumber=21, root_total=20)
        self.assertEqual(app.considering, "Ng1-f3")

    def key(self, app, name):
        app.keyboard(SimpleNamespace(widget=app.root, keysym=name, state=0, char=""))

    def wait_engine(self, app, predicate, timeout=20):
        end = time.monotonic() + timeout
        while not predicate():
            if app.failure:
                self.fail(app.failure)
            left = end - time.monotonic()
            if left <= 0:
                self.fail(f"Timed out in {app.mode}, job={app.job}, notice={app.notice}, "
                          f"trace={list(app.bridge.trace or [])[-8:]}")
            try:
                event = app.bridge.events.get(timeout=min(left, .25))
            except Empty:
                continue
            app.on_event(event)
            self.drain_idles()

    def test_study_a_finished_position(self):
        """F6 and F4 can study a resigned game without reopening it."""
        app=self.open_app(EngineBridge(trace=True))
        app.prefs["seconds"]=1
        self.wait_engine(app,lambda:bool(app.applied))
        app.dismiss_splash()
        game=chess.pgn.read_game(io.StringIO('[Result "1-0"]\n[Termination "time forfeit"]\n\n1. e4 e5 1-0'))
        app.load_doc(game)
        expected=app.board.fen()
        self.key(app,"F6")
        self.wait_engine(app,lambda:app.info.get("nodes",0)>0 and bool(app.info.get("score")))
        self.assertFalse(app.can_enter())
        app.stop_analysis()
        self.key(app,"F4")
        self.wait_engine(app,lambda:app.job is None and app.notice.startswith("Hint:"))
        self.assertEqual(app.board.fen(),expected)
        self.assertEqual(app.recorded_result[0],"1-0")

    def test_book_enabled_analysis_hint_and_restart(self):
        """F6 and F4 perform live searches from the book opening; restart closes the search."""
        bridge = EngineBridge(trace=True)
        self.addCleanup(bridge.close)
        app = self.open_app(bridge)
        app.prefs["seconds"] = 1
        self.wait_engine(app, lambda: app.applied.get("OwnBook") is True)
        self.assertGreater(len(app.book_moves()), 0)
        app.dismiss_splash()
        app.monitor()
        self.key(app, "F4")
        self.wait_engine(app, lambda: app.notice.startswith("Hint:"))
        self.assertGreater(app.info.get("nodes", 0), 0)
        self.assertIn(app.board.parse_san(app.notice.split(": ", 1)[1]), app.board.legal_moves)
        self.assertEqual(app.cursor, 0)
        self.key(app, "F6")
        self.wait_engine(app, lambda: app.info.get("depth", 0) >= 4 and app.info.get("nodes", 0) > 0)
        self.assertEqual(app.job, "analysis")
        self.assertIn(app.info["pv"][0], app.board.legal_moves)
        self.assertIn("go infinite", bridge.trace)
        self.assertTrue(app.prefs["engine"]["OwnBook"])
        self.assertEqual(app.board.fen(), chess.STARTING_FEN)
        app.restart_engine()
        self.assertFalse(bridge.thread.is_alive())
        self.assertIn("quit", bridge.trace)
        self.wait_engine(app, lambda: app.ready and app.applied.get("OwnBook") is True)
        self.assertTrue(app.paused)
        self.assertIsNone(app.clock_mark)
        self.assertIsNone(app.job)
        replacement = app.bridge
        app.close()
        self.assertFalse(replacement.thread.is_alive())

    def test_close_while_idle_is_stopping_analysis(self):
        """Closing during an in-flight analysis stop terminates the native session."""
        stopping = threading.Event()

        class StoppingBridge(EngineBridge):
            async def _search(self, *args):
                try:
                    await super()._search(*args)
                except asyncio.CancelledError:
                    stopping.set()
                    # Give close() a repeatable window during the session's await of this task.
                    await asyncio.sleep(1)
                    raise

        bridge = StoppingBridge(trace=True)
        app = self.open_app(bridge)
        self.wait_engine(app, lambda: bool(app.applied))
        app.dismiss_splash()
        app.monitor()
        self.key(app, "F6")
        self.wait_engine(app, lambda: app.info.get("depth", 0) >= 4)
        app.stop_work()
        self.assertTrue(stopping.wait(timeout=3))
        try:
            bridge.close()
            self.assertFalse(bridge.thread.is_alive())
            self.assertIn("quit", bridge.trace)
        finally:
            if bridge.thread.is_alive():
                bridge.loop.call_soon_threadsafe(bridge.requests.put_nowait, ("quit", ()))
                bridge.thread.join(timeout=4)

    def test_configuration_before_first_move_and_clock(self):
        """Startup and changed engine options hold both the clock and play until acknowledged."""
        app = self.open_app()
        app.prefs.update(level="Game clock", minutes=5)
        app.dismiss_splash()
        app.on_event(("ready", None, ("Test UCI", {})))
        old_id = app.config_id
        app.prefs["engine"]["Threads"] = 2
        app.apply_engine()
        current_id = app.config_id
        self.assertNotEqual(current_id, old_id)
        app.play_as(chess.BLACK)
        self.key(app, "F4")
        app.on_event(("configured", old_id, {"Threads": 1}))
        app.schedule()
        self.assertIsNone(app.clock_mark)
        self.assertEqual(app.time_left(), [300., 300.])
        self.assertIsNone(app.job)
        calls = app.bridge.send.call_args_list
        self.assertFalse(any(call.args[0] in ("play", "hint") for call in calls))
        settings = dict(app.prefs["engine"])
        app.on_event(("configured", current_id, settings))
        self.assertEqual(app.applied, settings)
        self.assertIsNone(app.clock_mark)
        self.assertEqual(app.job, "play")
        request = app.bridge.send.call_args.args
        self.assertEqual((request[0], request[4]["Threads"]), ("play", 2))

    def test_live_epd_clock_and_fen(self):
        """A real EPD search freezes the game clock and copies and saves the displayed puzzle."""
        bridge = EngineBridge(trace=True)
        self.addCleanup(bridge.close)
        app = self.open_app(bridge)
        app.prefs.update(level="Game clock", sound=False)
        self.wait_engine(app, lambda: app.applied.get("OwnBook") is True)
        app.dismiss_splash()
        app.monitor()
        for san in ("c4", "e5"):
            app.push(app.board.parse_san(san))
        app.play_as(chess.WHITE)
        self.assertIsNotNone(app.clock_mark)
        app.clock_mark -= 3
        remaining_before = app.time_left()[chess.WHITE]
        elapsed_before = app.elapsed_now()[chess.WHITE]
        puzzle = chess.Board("k7/8/2K5/8/8/8/8/R7 b - - 0 1")
        only_move, = puzzle.legal_moves
        self.assertNotEqual(puzzle.fen(), app.board.fen())
        dest = self.folder / "native.tsv"
        app.begin_epd([(puzzle, {"bm": [only_move]}, "forced")], 1, dest)
        self.assertIsNone(app.clock_mark)
        self.assertLessEqual(app.time_left()[chess.WHITE], remaining_before)
        self.assertGreaterEqual(app.elapsed_now()[chess.WHITE], elapsed_before)
        frozen = self.record(app)
        app.copy_fen()
        app.root.clipboard_append.assert_called_once_with(puzzle.fen())
        fen_file = self.folder / "puzzle.fen"
        with patch("classic.filedialog.asksaveasfilename", return_value=str(fen_file)):
            app.save_fen()
        self.assertEqual(fen_file.read_text(encoding="utf-8").strip(), puzzle.fen())
        self.drain_idles()
        self.wait_engine(app, lambda: app.suite is None)
        self.assertEqual(app.mode, "Play")
        self.assertTrue(app.paused)
        self.assertIsNone(app.clock_mark)
        self.assertEqual(self.record(app), frozen)
        self.assertIn("position fen " + puzzle.fen(), bridge.trace)
        with dest.open(encoding="utf-8", newline="") as stream:
            self.assertEqual(list(csv.reader(stream, delimiter="\t")),
                             [["forced", "Kb8", "bm Kb8", "pass"]])

    def game_in_review(self):
        app = self.open_app()
        app.prefs.update(sound=False, level="Game clock", minutes=6)
        app.dismiss_splash()
        app.monitor()
        for san in ("c4", "e5", "Nc3"):
            self.assertTrue(app.push(app.board.parse_san(san)))
        app.navigate(-1)
        app.clocks = [127.25, 238.875]
        app.elapsed = [2.75, 4.125]
        app.autosave()
        app.ready = True
        return app

    def record(self, app):
        return deepcopy((app.board.fen(), app.board.move_stack, app.moves, app.cursor, app.pgn(),
                         app.clocks, app.elapsed, app.clock_history, app.elapsed_history,
                         app.book_trace, app.game_key, app.recorded_result))

    def epd_best(self, app, move, token=None):
        result = chess.engine.PlayResult(move, None)
        app.on_event(("best", app.token if token is None else token, result))
        self.drain_idles()

    def test_invalid_epd_move_operands(self):
        """Quoted and numerical bm/am operands report the input line before opening a result file."""
        app = self.game_in_review()
        original = self.record(app)
        suite = self.folder / "operands.epd"
        start = chess.Board()
        valid = start.epd() + " bm e4; am d4;"
        suite.write_text(valid, encoding="utf-8")
        position, = app.read_positions(suite)
        self.assertEqual(position[1]["bm"], [start.parse_san("e4")])
        self.assertEqual(position[1]["am"], [start.parse_san("d4")])
        for tag in ("bm", "am"):
            for operand in ('"e4"', '12', '1.5', ''):
                with self.subTest(tag=tag, operand=operand):
                    suite.write_text(f"{valid}\n# comment\n{start.epd()} {tag} {operand};",
                                     encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, f"Line 3:.*{tag}"):
                        app.read_positions(suite)
        with patch("classic.filedialog.askopenfilename", return_value=str(suite)), \
             patch("classic.filedialog.asksaveasfilename") as choose_output, \
             patch("classic.messagebox.showerror") as error:
            app.analyze_epd()
        error.assert_called_once()
        choose_output.assert_not_called()
        self.assertIsNone(app.suite)
        self.assertEqual(self.record(app), original)

    def test_epd_complete_and_score(self):
        """Batch analysis preserves the reviewed game and writes quoted IDs, bm/am and terminal rows."""
        app = self.game_in_review()
        original = self.record(app)
        recovery = (self.folder / "session.json").read_bytes()
        start = chess.Board()
        e4, d4 = map(start.parse_san, ("e4", "d4"))
        identifier = 'Puzzle\t"A"'
        mate = chess.Board("7k/5KQ1/8/8/8/8/8/8 b - - 0 1")
        draw = chess.Board("8/8/8/8/8/4k3/8/4K3 w - - 0 1")
        suite = self.folder / "problems.epd"
        suite.write_text("\n".join([start.epd(bm=[e4], am=[d4], id=identifier),
                                    start.epd(bm=[d4, e4], am=[d4], id="overlap"),
                                    start.epd(am=[d4], id="avoid"), mate.epd(id="mate"),
                                    draw.epd(id="bare kings")]), encoding="utf-8")
        dest = self.folder / "results.tsv"
        with patch("classic.filedialog.askopenfilename", return_value=str(suite)), \
             patch("classic.fields", return_value={"sec": 2}), \
             patch("classic.filedialog.asksaveasfilename", return_value=str(dest)):
            app.analyze_epd()
        self.drain_idles()
        for idx, best in enumerate((e4, d4, e4)):
            self.assertEqual((app.mode, app.job, app.suite["index"]), ("EPD", "epd", idx))
            self.assertEqual(self.record(app), original)
            self.assertIsNone(app.clock_mark)
            self.assertEqual(app.display_board().fen(), start.fen())
            call = app.bridge.send.call_args.args
            self.assertEqual((call[0], call[2].fen(), call[3].time), ("epd", start.fen(), 2))
            self.assertIs(call[4]["OwnBook"], False)
            app.autosave()
            self.assertEqual((self.folder / "session.json").read_bytes(), recovery)
            self.epd_best(app, best)
        self.assertIsNone(app.suite)
        self.assertTrue(app.paused)
        self.assertEqual(app.mode, "Monitor")
        self.assertIsNone(app.clock_mark)
        self.assertEqual(self.record(app), original)
        calls = [call for call in app.bridge.send.call_args_list if call.args[0] == "epd"]
        self.assertEqual(len(calls), 3)
        with dest.open(encoding="utf-8", newline="") as stream:
            header, first, overlap, avoid, checkmate, drawn = csv.reader(stream, delimiter="\t")
        self.assertEqual(header, ["Position", "Best move", "Expected", "Verdict"])
        self.assertEqual(first, [identifier, "e4", "bm e4; am d4", "pass"])
        self.assertEqual(overlap[0:2] + overlap[3:], ["overlap", "d4", "miss"])
        self.assertEqual(avoid, ["avoid", "e4", "am d4", "pass"])
        self.assertEqual(checkmate, ["mate", "-", "", ""])
        self.assertEqual(drawn, ["bare kings", "-", "", ""])

    def test_epd_pause_stop_and_close(self):
        """Pause, resume, stop and close discard obsolete EPD replies and preserve the game."""
        app = self.game_in_review()
        original = self.record(app)
        start = chess.Board()
        move = start.parse_san("e4")
        positions = [(start, {"bm": [move]}, "stop")]
        dest = self.folder / "stopped.tsv"
        app.begin_epd(positions, 3, dest)
        self.drain_idles()
        self.assertEqual(app.job, "epd")
        token = app.token
        self.key(app, "space")
        self.epd_best(app, move, token)
        self.assertTrue(app.paused)
        self.assertEqual(app.suite["index"], 0)
        self.key(app, "Left")
        app.menu = 0
        take_back = next(i for i, item in enumerate(app.menus[0]) if "Take back" in item[0])
        app.invoke(take_back)
        self.assertEqual(self.record(app), original)
        self.key(app, "space")
        self.assertEqual(app.job, "epd")
        self.assertNotEqual(app.token, token)
        resumed = app.token
        app.stop_analysis()
        self.epd_best(app, move, resumed)
        self.assertEqual(app.mode, "Monitor")
        self.assertTrue(app.paused)
        self.assertIsNone(app.clock_mark)
        self.assertEqual(self.record(app), original)
        self.assertFalse(dest.exists() and dest.read_bytes())
        app.begin_epd(positions, 3, dest)
        self.drain_idles()
        app.close()
        reopened = self.open_app()
        self.assertTrue(reopened.paused)
        self.assertEqual(reopened.mode, "Monitor")
        self.assertEqual(self.record(reopened), original)

    def preserved(self, path, contents):
        return any(f != path and f.is_file() and f.stat().st_size == len(contents)
                   and f.read_bytes() == contents for f in self.folder.iterdir())

    def test_malformed_profile_bytes(self):
        """Unreadable settings and session files get safe defaults and byte-identical backups."""
        settings = self.folder / "settings.json"
        session = self.folder / "session.json"
        bad_prefs = b'{"engine":\xff'
        bad_session = b'{"pgn":"truncated'
        settings.write_bytes(bad_prefs)
        session.write_bytes(bad_session)
        app = self.open_app()
        self.assertEqual(app.prefs, DEFAULTS)
        self.assertEqual(app.board.fen(), chess.STARTING_FEN)
        self.assertTrue(app.paused)
        app.close()
        self.assertTrue(self.preserved(settings, bad_prefs), "Lost the unreadable settings bytes")
        self.assertTrue(self.preserved(session, bad_session), "Lost the unreadable recovery bytes")
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), DEFAULTS)
        self.assertIn("pgn", json.loads(session.read_text(encoding="utf-8")))

    def test_invalid_fields_and_recoverable_game(self):
        """Stale preference values default individually and damaged clocks retain the readable PGN."""
        app = self.game_in_review()
        expected_moves = app.moves.copy()
        app.close()
        settings = self.folder / "settings.json"
        settings.write_text(json.dumps({"minutes": -1, "depth": True, "level": {}, "flipped": True,
                                        "colors": ["#abcdef", "no"], "sound": "off",
                                        "engine": {"Threads": "four", "Ponder": True}}), encoding="utf-8")
        path = self.folder / "session.json"
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved["clocks"] = ["bad", 30]
        contents = json.dumps(saved).encode()
        path.write_bytes(contents)
        reopened = self.open_app()
        for field in ("minutes", "level", "depth", "colors", "sound"):
            self.assertEqual(reopened.prefs[field], DEFAULTS[field])
        self.assertTrue(reopened.prefs["flipped"])
        self.assertEqual(reopened.prefs["engine"]["Threads"], DEFAULTS["engine"]["Threads"])
        self.assertTrue(reopened.prefs["engine"]["Ponder"])
        self.assertEqual(reopened.moves, expected_moves)
        self.assertEqual(reopened.cursor, len(expected_moves))
        self.assertTrue(reopened.paused)
        self.assertIsNone(reopened.clock_mark)
        self.assertTrue(all(isinstance(t, (float, int)) and t >= 0 for t in reopened.clocks))
        reopened.close()
        self.assertTrue(self.preserved(path, contents))

    def test_two_windows_keep_games_and_share_books(self):
        """Two windows restore separate games and settings and see each other's book edits."""
        primary = self.open_app()
        secondary = self.open_app()
        self.assertEqual(primary.folder, self.folder)
        self.assertEqual(secondary.folder, self.folder / "windows" / "2")
        for app, san, flipped in ((primary, "e4", False), (secondary, "d4", True)):
            app.prefs.update(sound=False, flipped=flipped)
            app.monitor()
            self.assertTrue(app.push(app.board.parse_san(san)))
            app.save_settings()
        primary_document = (primary.folder / "session.json").read_bytes()
        primary_settings = (primary.folder / "settings.json").read_bytes()
        shared = secondary.library.create("Two windows")
        self.assertEqual(primary.library.books()[shared], "Two windows")
        board = chess.Board()
        move = board.parse_san("c4")
        def grade():
            rows = primary.library.entries(shared, board, [(move, 4)])
            return next(row.grade for row in rows if row.move == move)
        self.assertEqual(grade(), 4)
        secondary.library.grade_moves(shared, [(board, move)], 7)
        self.assertEqual(grade(), 7)
        secondary.close()
        self.assertEqual((primary.folder / "session.json").read_bytes(), primary_document)
        self.assertEqual((primary.folder / "settings.json").read_bytes(), primary_settings)
        again = self.open_app()
        self.assertEqual(again.folder, secondary.folder)
        self.assertEqual(again.moves, [board.parse_san("d4")])
        self.assertTrue(again.prefs["flipped"])
        primary.close()
        first_slot = self.open_app()
        self.assertEqual(first_slot.folder, self.folder)
        self.assertEqual(first_slot.moves, [board.parse_san("e4")])
        self.assertFalse(first_slot.prefs["flipped"])


def run(check=None):
    """Run standalone or report completed checks to the packaged self-test."""
    names = []
    for case in unittest.defaultTestLoader.loadTestsFromTestCase(RuntimeChecks):
        result = unittest.TestResult()
        case.run(result)
        if result.errors or result.failures:
            raise AssertionError((result.errors + result.failures)[0][1])
        name = case.shortDescription()
        names.append(name)
        if check is not None:
            check(name, True)
    return names


if __name__ == "__main__":
    unittest.main(verbosity=2)
