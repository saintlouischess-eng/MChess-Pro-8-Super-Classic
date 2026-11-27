"""Position observations survive a busy shared store and a window restart."""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import chess
import chess.engine

from position_learning import PositionLearning
from position_outbox import PositionOutbox


class PositionOutboxTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name)
        self.slot = self.profile / "windows" / "2"
        self.outbox = PositionOutbox(self.slot)
        self.store = PositionLearning(self.profile)
        self.addCleanup(self.store.close)
        self.locker = sqlite3.connect(self.store.path)
        self.addCleanup(self.locker.close)
        self.board = chess.Board()
        self.board.push_san("e4")
        self.move = self.board.parse_san("Nf6")
        self.sample = {"depth": 5, "nodes": 317, "pv": [self.move], "raw_score": -99,
                       "score": chess.engine.PovScore(chess.engine.Cp(-49), chess.BLACK)}

    def observe(self, game="live", **changes):
        return self.outbox.record(self.store, game, self.board, self.move, self.sample | changes, -20, -40)

    def test_live_sample_survives_writer_lock_and_slot_restart(self):
        self.locker.execute("BEGIN IMMEDIATE")
        self.assertFalse(self.observe())
        self.assertTrue(self.store.busy)
        expected_fen = self.board.fen()
        self.board.push(self.move)
        paths = list(self.outbox.folder.glob("*.json"))
        self.assertEqual(len(paths), 1)
        self.assertFalse(PositionOutbox(self.profile).tick(self.store))
        self.assertFalse(self.outbox.tick(self.store))
        self.locker.rollback()
        self.store.close()
        restored = PositionLearning(self.profile)
        self.addCleanup(restored.close)
        reopened = PositionOutbox(self.slot)
        self.assertTrue(reopened.tick(restored))
        self.assertFalse(paths[0].exists())
        row, = restored.history()
        self.assertEqual((row["game"], row["fen"], row["move"], row["depth"], row["nodes"]),
                         ("live", expected_fen, "g8f6", 5, 317))
        self.assertEqual((row["score"], row["previous_cp"], row["raw_score"], row["previous_raw"]),
                         (-49, -20, -99, -40))

    def test_retry_after_commit_is_idempotent_and_queue_is_bounded_per_tick(self):
        self.locker.execute("BEGIN IMMEDIATE")
        self.assertFalse(self.observe("first"))
        self.assertFalse(self.observe("second", depth=6))
        self.locker.rollback()
        self.assertTrue(self.store.retry(force=True))
        with patch.object(Path, "unlink", side_effect=PermissionError("in use")):
            self.assertTrue(self.outbox.tick(self.store))
        row, = self.store.history()
        self.assertEqual((row["samples"], row["depth"]), (1, 5))
        self.assertEqual(len(list(self.outbox.folder.glob("*.json"))), 2)
        reopened = PositionOutbox(self.slot)
        self.assertFalse(reopened.tick(self.store))
        self.assertTrue(reopened.tick(self.store))
        row, = self.store.history()
        self.assertEqual((row["samples"], row["depth"]), (2, 6))
        with patch.object(self.store, "record", side_effect=AssertionError("empty queue touched database")):
            self.assertFalse(reopened.tick(self.store))

    def test_busy_store_never_queues_bounds_or_repetition_history(self):
        self.locker.execute("BEGIN IMMEDIATE")
        self.assertFalse(self.observe())
        self.assertTrue(self.store.busy)
        self.assertFalse(self.observe("bound", upperbound=True))
        self.board.push_san("Nf6")
        self.board.push_san("Nf3")
        self.board.push_san("Ng8")
        self.board.push_san("Ng1")
        self.assertTrue(self.board.is_repetition(2))
        self.assertFalse(self.observe("repeat"))
        self.assertEqual(len(list(self.outbox.folder.glob("*.json"))), 1)

    def test_permanent_database_error_never_creates_an_outbox(self):
        self.store.close()
        self.locker.close()
        self.store.path.write_bytes(b"damaged database")
        self.assertFalse(self.store.retry(force=True))
        self.assertTrue(self.store.unavailable)
        self.assertFalse(self.store.busy)
        self.assertFalse(self.observe())
        self.assertFalse(self.outbox.folder.exists())
        self.assertEqual(self.store.path.read_bytes(), b"damaged database")


if __name__ == "__main__":
    unittest.main()
