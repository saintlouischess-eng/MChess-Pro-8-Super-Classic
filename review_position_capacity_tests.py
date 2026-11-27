"""Capacity, retention and snapshot regressions on temporary Classic databases."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import chess

import position_learning
from position_learning import DEFAULT_CAPACITY_PER_COLOR, MAX_CAPACITY_PER_COLOR, DeferredPositionHints, PositionLearning
from review_position_store_tests import report


class CapacityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.store = self.open()

    def open(self):
        store = PositionLearning(self.folder)
        self.addCleanup(store.close)
        self.assertFalse(store.unavailable)
        return store

    def record(self, clock, *, white=True, store=None, game="original", nodes=1500):
        board = chess.Board()
        if not white:
            board.push_san("Nf3")
        board.halfmove_clock = clock
        move = board.parse_san("Nf3" if white else "Nf6")
        return (store or self.store).record(game, board, move, report(board, move, nodes=nodes), 80)

    def test_migrate_v2_and_adjust_both_colors_without_losing_evidence(self):
        self.assertTrue(self.store.set_capacity(2))
        for clock in range(5):
            for side in (True, False):
                self.assertTrue(self.record(clock, white=side))
        retired = self.store.history()[-1]["id"]
        self.assertTrue(self.store.set_active(retired, False))
        samples = [tuple(r) for r in self.store.db.execute("SELECT * FROM samples ORDER BY id")]
        ids = [row["id"] for row in self.store.history()]
        with self.store.db:
            self.store.db.execute("DROP TABLE learning_settings")
            self.store.db.execute("DROP INDEX position_history")
            self.store.db.execute("PRAGMA user_version=2")
        self.store.close()
        other = self.open()
        self.assertEqual(other.capacity, DEFAULT_CAPACITY_PER_COLOR)
        self.assertEqual(other.stats()["saved_capacity"], 0)
        self.assertEqual(other.stats()["active"], 9)
        self.assertEqual([row["id"] for row in other.history()], ids)
        self.assertEqual([tuple(r) for r in other.db.execute("SELECT * FROM samples ORDER BY id")], samples)
        self.assertTrue(other.set_capacity(1))
        self.assertEqual([h[0].split()[-2] for h in other.hints()], ["4", "4"])
        self.assertTrue(other.set_capacity(3))
        self.assertEqual([h[0].split()[-2] for h in other.hints()], ["4", "3", "2"] * 2)
        self.assertEqual(other.history()[-1]["inactive_reason"], "Disabled")
        self.assertEqual(other.stats()["pruned"], 0)

    def test_default_reads_more_than_legacy_256_slots_and_reopens(self):
        for first in ("e4", "d4", "c4", "Nf3"):
            board = chess.Board()
            board.push_san(first)
            board.push_san("Nf6")
            move = board.parse_san("g3")
            for clock in range(70):
                board.halfmove_clock = clock
                self.assertTrue(self.store.record("expanded", board, move, report(board, move), 80))
        self.assertEqual(self.store.stats()["white_active"], 280)
        self.assertEqual(len(self.store.hints()), 280)
        self.assertEqual(len(self.open().hints()), 280)
        self.assertTrue(self.store.set_capacity(256))
        self.assertEqual(self.store.stats()["retired"], 24)
        self.assertTrue(self.store.set_capacity(280))
        self.assertEqual(len(self.store.hints()), 280)

    def test_saved_limit_preview_prunes_oldest_unprotected_and_all_its_samples(self):
        for clock in range(5):
            self.assertTrue(self.record(clock))
        oldest = self.store.history()[-1]["id"]
        self.assertTrue(self.record(0, game="deeper", nodes=2000))
        self.assertTrue(self.store.set_capacity(2))
        self.assertTrue(self.store.set_active(oldest, False))
        before = self.store.stats()
        plan = self.store.preview_limits(2, 3)
        self.assertEqual((plan["prune_white"], plan["prune_black"]), (2, 0))
        self.assertEqual(self.store.stats(), before)
        self.assertTrue(self.store.set_limits(2, 3, guard=plan["guard"], max_prune=plan["prune"]))
        self.assertTrue(self.store.set_capacity(3))
        self.assertEqual(self.store.stats()["saved_capacity"], 3)
        self.assertEqual(len(self.store.evidence(oldest)), 2)
        self.assertEqual({r["fen"].split()[-2] for r in self.store.history()}, {"0", "3", "4"})
        self.assertTrue(self.record(5))
        after = self.store.stats()
        self.assertEqual((after["total"], after["active"], after["samples"]), (3, 2, 4))
        self.assertEqual((after["pruned"], after["white_pruned"], after["black_pruned"]), (3, 3, 0))
        self.assertEqual(after["file_bytes"], self.store.path.stat().st_size)
        self.assertLessEqual(after["reusable_bytes"], after["database_bytes"])
        self.assertFalse(self.store.db.execute("PRAGMA foreign_key_check").fetchall())
        # Deleting the highest ID also must not let a later position inherit it.
        fresh_id = self.store.history()[0]["id"]
        self.assertTrue(self.store.set_limits(1, 1))
        self.assertFalse(self.record(6))  # The only saved slot is protected.
        self.assertTrue(self.store.set_active(oldest, True))
        self.assertTrue(self.record(6))
        self.assertGreater(self.store.history()[0]["id"], fresh_id)
        self.assertFalse(self.store.set_active(fresh_id, False))
        self.assertEqual(self.store.stats()["samples"], 1)

    def test_full_protected_side_does_not_block_other_color(self):
        self.assertTrue(self.store.set_limits(2, 2))
        for clock in range(2):
            self.assertTrue(self.record(clock))
            self.assertTrue(self.store.set_active(self.store.history()[0]["id"], False))
        before = self.store.stats()
        self.assertFalse(self.store.preview_limits(1, 1)["valid"])
        self.assertFalse(self.store.set_limits(1, 1))
        self.assertIn("disabled", self.store.limits_error)
        self.assertFalse(self.record(4))
        self.assertEqual(self.store.stats(), before)
        self.assertTrue(self.record(0, nodes=2300, game="better"))
        for clock in range(4):
            self.assertTrue(self.record(clock, white=False))
        stats = self.store.stats()
        self.assertEqual((stats["white_saved"], stats["white_disabled"], stats["white_pruned"]), (2, 2, 0))
        self.assertEqual((stats["black_saved"], stats["black_active"], stats["black_pruned"]), (2, 2, 2))

    def test_preview_invalidated_by_other_window_and_limits_shared_live(self):
        for clock in range(4):
            self.assertTrue(self.record(clock))
        other = self.open()
        preview = self.store.preview_limits(2, 2)
        self.assertTrue(other.set_active(other.history()[0]["id"], False))
        self.assertFalse(self.store.set_limits(2, 2, guard=preview["guard"], max_prune=preview["prune"]))
        self.assertEqual(self.store.stats()["total"], 4)
        plan = self.store.preview_limits(2, 2)
        self.assertTrue(self.store.set_limits(2, 2, guard=plan["guard"], max_prune=plan["prune"]))
        self.assertEqual(other.capacity, 2)
        self.assertTrue(self.record(6, store=other))
        self.assertEqual(self.store.stats()["white_pruned"], 3)
        self.assertEqual(self.open().stats(), self.store.stats())
        for active, saved in ((0, 0), (True, 0), (MAX_CAPACITY_PER_COLOR + 1, 0), (2, 1), (1, -1), (2, 2.5)):
            with self.subTest(active=active, saved=saved):
                preview = self.store.preview_limits(active, saved)
                self.assertFalse(preview["valid"])
                self.assertEqual(preview["current_limits"], (2, 2))
                self.assertFalse(self.store.set_limits(active, saved))
                self.assertEqual(self.store.capacity, 2)
        self.assertTrue(self.store.set_limits(MAX_CAPACITY_PER_COLOR, 0))

    def test_forced_failure_after_pruning_rolls_back_eviction_and_settings(self):
        for clock in range(3):
            self.assertTrue(self.record(clock))
        self.assertTrue(self.store.set_limits(3, 3))
        before = self.store.hints()
        with self.store.db:
            self.store.db.execute("""CREATE TRIGGER reject_sample BEFORE INSERT ON samples
                                     BEGIN SELECT RAISE(ABORT,'simulated failure'); END""")
        self.assertFalse(self.record(4))
        self.assertIn("simulated failure", self.store.unavailable)
        restored = self.open()
        self.assertEqual(restored.hints(), before)
        self.assertEqual(restored.stats()["pruned"], 0)
        self.assertFalse(restored.db.execute("PRAGMA foreign_key_check").fetchall())
        with restored.db:
            restored.db.execute("""CREATE TRIGGER reject_pruning BEFORE DELETE ON positions
                                   BEGIN SELECT RAISE(ABORT,'cannot delete'); END""")
        self.assertFalse(restored.set_limits(1, 1))
        reopened = self.open()
        self.assertEqual(reopened.hints(), before)
        self.assertEqual((reopened.capacity, reopened.stats()["saved_capacity"]), (3, 3))

    def test_immutable_snapshots_page_order_and_warm_incremental_updates(self):
        self.assertTrue(self.store.set_limits(3, 4))
        self.assertEqual(self.store.hint_snapshot(), ())
        for clock in range(6):
            self.assertTrue(self.record(clock))
        snapshot = self.store.hint_snapshot()
        self.assertIs(self.store.hint_snapshot(), snapshot)
        with patch.object(position_learning, "_checked_hint", side_effect=AssertionError("unexpected full scan")):
            self.assertTrue(self.record(3, game="improved", nodes=2000))
            self.assertEqual([h[0].split()[-2] for h in self.store.hint_snapshot()], ["3", "5", "4"])
            self.assertTrue(self.record(6))
            self.assertEqual([h[0].split()[-2] for h in self.store.hint_snapshot()], ["6", "3", "5"])
        self.assertEqual([h[0].split()[-2] for h in snapshot], ["5", "4", "3"])
        history = self.store.history()
        self.assertEqual(self.store.history(2, 2), history[2:])
        # Raw edits must invalidate the per-window shortcut, even with the same sample ID.
        with self.store.db:
            self.store.db.execute("UPDATE samples SET score=19999 WHERE id=(SELECT max(id) FROM samples)")
        self.assertEqual(self.store.hint_snapshot(), ())
        self.assertTrue(self.store.unavailable)

    @patch.object(position_learning, "_DEFER_HINTS_ABOVE", 2)
    def test_worker_read_snapshot_is_consistent_across_a_concurrent_commit(self):
        for clock in range(4):
            self.assertTrue(self.record(clock))
        other = self.open()
        self.assertEqual(self.store.db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        request = self.store.search_snapshot()
        self.assertIsInstance(request, DeferredPositionHints)
        self.assertIs(request, self.store.search_snapshot())
        started, resume = Event(), Event()
        check = position_learning._checked_hint

        def pause_once(*args):
            if not started.is_set():
                started.set()
                self.assertTrue(resume.wait(timeout=5))
            return check(*args)

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(position_learning, "_checked_hint", pause_once):
            future = pool.submit(request.resolve)
            try:
                self.assertTrue(started.wait(timeout=5))
                self.assertTrue(self.record(5, store=other))
            finally:
                resume.set()
            first = future.result(timeout=5)
        self.assertFalse(first.error)
        self.assertEqual(len(first.entries), 4)
        self.assertFalse(self.store.adopt_snapshot(request, first))
        second_request = self.store.search_snapshot()
        self.assertFalse(self.store.adopt_snapshot(second_request, first))
        with ThreadPoolExecutor(max_workers=1) as pool:
            second = pool.submit(second_request.resolve).result(timeout=5)
        self.assertTrue(self.store.adopt_snapshot(second_request, second))
        self.assertEqual(len(second.entries), 5)
        self.assertIs(self.store.search_snapshot(), second.entries)
        with patch.object(position_learning, "_active_rows", side_effect=AssertionError("duplicate cold read")):
            self.assertTrue(self.record(6))
            self.assertEqual(len(self.store.search_snapshot()), 6)

    @patch.object(position_learning, "_DEFER_HINTS_ABOVE", 2)
    def test_readonly_worker_closes_connections_and_rejects_corrupted_hints(self):
        for clock in range(4):
            self.assertTrue(self.record(clock))
        request = self.store.search_snapshot()
        connect = sqlite3.connect
        connections = []

        def observe(database, **options):
            self.assertIn("?mode=ro", database)
            connection = connect(database, **options)
            connections.append(connection)
            return connection

        with patch.object(position_learning.sqlite3, "connect", observe):
            result = request.resolve()
            self.assertTrue(self.store.adopt_snapshot(request, result))
            with self.store.db:
                self.store.db.execute("UPDATE samples SET nodes=0 WHERE id=1")
            corrupt = self.store.search_snapshot()
            failed = corrupt.resolve()
            self.assertEqual(failed.entries, ())
            self.assertTrue(failed.error)
            self.assertFalse(self.store.adopt_snapshot(corrupt, failed))
            self.assertTrue(self.store.unavailable)
            self.assertFalse(self.store.busy)
        self.assertEqual(len(connections), 2)
        for connection in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")

    @patch.object(position_learning, "_DEFER_HINTS_ABOVE", 2)
    def test_busy_worker_does_not_adopt_across_reopen(self):
        for clock in range(3):
            self.assertTrue(self.record(clock))
        request = self.store.search_snapshot()
        locker = sqlite3.connect(self.store.path)
        self.addCleanup(locker.close)
        locker.execute("BEGIN EXCLUSIVE")
        result = request.resolve()
        self.assertTrue(result.busy)
        self.assertEqual(result.entries, ())
        locker.rollback()
        self.assertFalse(self.store.adopt_snapshot(request, result))
        self.assertTrue(self.store.busy)
        self.assertTrue(self.store.retry(force=True))
        fresh = self.store.search_snapshot()
        self.assertFalse(self.store.adopt_snapshot(request, result))
        self.assertTrue(self.store.adopt_snapshot(fresh, fresh.resolve()))

    def test_two_writers_keep_distinct_limits_atomic(self):
        self.assertTrue(self.store.set_limits(2, 3))

        def write(start):
            store = PositionLearning(self.folder)
            try:
                for clock in range(start, start + 5):
                    for _ in range(10):
                        if self.record(clock, store=store):
                            break
                        self.assertTrue(store.busy, store.unavailable)
                        store.retry(force=True)
                    else:
                        self.fail("writer remained busy")
            finally:
                store.close()

        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(write, (0, 10)))
        stats = self.store.stats()
        self.assertEqual((stats["active"], stats["total"], stats["pruned"]), (2, 3, 7))
        self.assertEqual(len(self.store.hint_snapshot()), 2)


if __name__ == "__main__":
    unittest.main()
