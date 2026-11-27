"""Position learning tests. Every database lives in a temporary Classic profile."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import chess
import chess.engine

from position_learning import PositionLearning, position_key, sample_cp


def report(board, move, cp=20, depth=6, nodes=1800, **extra):
    return dict(depth=depth, nodes=nodes, pv=[move],
                score=chess.engine.PovScore(chess.engine.Cp(cp), board.turn), **extra)


class PositionStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.store = PositionLearning(self.folder)
        self.addCleanup(self.store.close)
        self.board = chess.Board()
        self.move = self.board.parse_san("Nf3")

    def record(self, game="one", board=None, uci="g1f3", previous_cp=80, **kwargs):
        if board is None:
            board = self.board
        move = board.parse_uci(uci)
        return self.store.record(game, board, move, report(board, move, **kwargs), previous_cp=previous_cp)

    def test_historical_trigger_boundaries_and_raw_rounding(self):
        self.assertFalse(self.record(previous_cp=None))
        self.assertFalse(self.record(cp=-79, previous_cp=-50))
        self.assertFalse(self.record(cp=200, previous_cp=240))
        self.assertFalse(self.record(cp=150, previous_cp=180))
        self.assertTrue(self.record(cp=150, previous_cp=181))
        self.assertEqual(self.store.history()[0]["reason"], "Score drop")
        b = self.board.copy()
        b.push(self.move)
        move = b.parse_san("Nf6")
        # A 29 cp displayed drop of 59 raw units qualifies; 58 does not.
        info = report(b, move, cp=-49, raw_score=-99)
        self.assertFalse(self.store.record("raw", b, move, info, previous_cp=-20, previous_raw=-41))
        self.assertTrue(self.store.record("raw", b, move, info, previous_cp=-20, previous_raw=-40))
        black = self.store.history()[0]
        self.assertEqual((black["side"],black["raw_score"],black["previous_raw"]), (0,-99,-40))

    def test_provenance_and_history_safeguards(self):
        b, m = self.board, self.move
        base = report(b, m)
        for change in ({"depth":3}, {"nodes":0}, {"upperbound":True}, {"lowerbound":True},
                       {"score":chess.engine.PovScore(chess.engine.Mate(3), b.turn)},
                       {"pv":[b.parse_san("d4")]}, {"multipv":2}, {"tbhits":1}, {"raw_score":-41},
                       {"depth":True}, {"nodes":2**63}):
            with self.subTest(change=change):
                self.assertIsNone(sample_cp(b,m,base | change))
        rep = b.copy()
        for san in ("Nf3","Nf6","Ng1","Ng8"):
            rep.push_san(san)
        self.assertIsNone(sample_cp(rep,m,base))
        rep.pop()
        move = rep.parse_san("Ng8")
        self.assertIsNone(sample_cp(rep,move,report(rep,move)))
        b.halfmove_clock = 94
        self.assertIsNone(sample_cp(b,m,base))
        self.assertEqual(self.store.history(), [])

    def test_transposition_actual_castling_and_legal_en_passant(self):
        b = chess.Board()
        for san in ("Nf3","Nf6","g3","g6"):
            b.push_san(san)
        other = chess.Board()
        for san in ("g3","g6","Nf3","Nf6"):
            other.push_san(san)
        self.assertEqual(b.epd(), other.epd())
        self.assertNotEqual(position_key(b), position_key(other))
        self.assertTrue(self.record(board=b, uci="f1g2"))
        self.assertFalse(self.record("two", board=other, uci="f1g2", depth=7, previous_cp=None))
        self.assertTrue(self.record("two", board=other, uci="f1g2", depth=7))
        self.assertEqual(self.store.hints(), [(other.fen(),"f1g2",7,20),(b.fen(),"f1g2",6,20)])
        later = other.copy(stack=False)
        later.fullmove_number += 4
        self.assertEqual(position_key(later), position_key(other))
        self.assertFalse(self.record("two", board=later, uci="f1g2", depth=8))
        self.assertTrue(self.record("three", board=later, uci="f1g2", depth=8, previous_cp=None))
        self.assertEqual(self.store.hints(), [(later.fen(),"f1g2",8,20),(b.fen(),"f1g2",6,20)])
        no_castle = other.copy(stack=False)
        no_castle.castling_rights &= ~chess.BB_H1
        self.assertNotEqual(position_key(other), position_key(no_castle))
        no_castle.turn = not no_castle.turn
        self.assertNotEqual(position_key(other).split()[1], position_key(no_castle).split()[1])
        ep = chess.Board()
        for san in ("e4","a6","e5","d5"):
            ep.push_san(san)
        without_ep = ep.copy(stack=False)
        without_ep.ep_square = None
        self.assertNotEqual(position_key(ep),position_key(without_ep))
        pinned = chess.Board("k3r3/8/8/3pP3/8/8/8/4K3 w - d6 0 1")
        self.assertFalse(pinned.has_legal_en_passant())
        self.assertEqual(position_key(pinned).split()[3], "-")

    def test_replacement_dedup_admin_disable_and_reopen(self):
        self.assertTrue(self.record())
        self.assertFalse(self.record(depth=9))
        self.assertFalse(self.record("two", depth=5))
        self.assertFalse(self.record("two", uci="d2d4", nodes=3000))
        self.assertTrue(self.record("two", previous_cp=None, nodes=3000))
        entry = self.store.history()[0]["id"]
        self.assertTrue(self.store.set_active(entry,False))
        self.assertTrue(self.record("three", uci="d2d4", depth=8, previous_cp=None))
        self.assertFalse(self.record("one", depth=10))
        self.assertEqual(self.store.hints(), [])
        self.assertEqual([r["reason"] for r in self.store.evidence(entry)],
                         ["Deeper search","Corroborated move","Score drop"])
        self.store.close()
        reopened = PositionLearning(self.folder)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.history()[0]["samples"], 3)
        self.assertEqual(reopened.hints(), [])
        self.assertTrue(reopened.set_active(entry,True))
        self.assertEqual(reopened.hints(), [(self.board.fen(),"d2d4",8,20)])

    def test_per_color_capacity_and_manual_restore(self):
        self.assertTrue(self.store.set_capacity(2))
        b = chess.Board()
        for san in ("Nf3", "Nf6", "g3", "g6", "Bg2", "Bg7"):
            move = b.parse_san(san)
            self.assertTrue(self.store.record("line",b,move,report(b,move),80))
            b.push(move)
        history = self.store.history()
        self.assertEqual(len(history), 6)
        self.assertEqual(sum(r["active"] for r in history), 4)
        self.assertEqual(len(self.store.hints(1)), 2)
        for side in (0,1):
            oldest = next(r for r in reversed(history) if r["side"] == side)
            self.assertEqual(oldest["inactive_reason"], "Capacity")
            self.assertTrue(self.store.set_active(oldest["id"],True))
        self.assertEqual(len(self.store.hints()), 4)
        self.assertEqual(sum(r["active"] for r in self.store.history()), 4)

    def test_concurrent_instances_duplicate_is_committed_once(self):
        def write(_):
            store = PositionLearning(self.folder)
            try:
                return store.record("shared-game",self.board,self.move,report(self.board,self.move),80)
            finally:
                store.close()
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(write, range(4))), 1)
        self.assertEqual(self.store.history()[0]["samples"], 1)

    def test_foreign_and_corrupt_databases_preserved(self):
        path = self.store.path
        self.store.close()
        path.unlink()
        with sqlite3.connect(path) as foreign:
            foreign.execute("CREATE TABLE unrelated(value)")
        foreign.close()
        for original in (path.read_bytes(), b"not sqlite"):
            path.write_bytes(original)
            store = PositionLearning(self.folder)
            self.assertTrue(store.unavailable)
            self.assertFalse(store.busy)
            self.assertEqual(store.hints(), [])
            store.close()
            self.assertEqual(path.read_bytes(), original)

    def test_lock_failure_retries_without_losing_records(self):
        self.assertTrue(self.record())
        locker = sqlite3.connect(self.store.path)
        self.addCleanup(locker.close)
        locker.execute("BEGIN EXCLUSIVE")
        self.assertEqual(self.store.hints(), [])
        self.assertTrue(self.store.unavailable)
        self.assertTrue(self.store.busy)
        locker.rollback()
        self.assertTrue(self.store.retry(force=True))
        self.assertFalse(self.store.busy)
        self.assertEqual(self.store.hints(), [(self.board.fen(),"g1f3",6,20)])

    def test_v1_clock_migration_preserves_evidence_and_user_disabled_state(self):
        self.assertTrue(self.record())
        original_id = self.store.history()[0]["id"]
        boards = []
        for halfmove in (2,4):
            board = self.board.copy()
            board.halfmove_clock = halfmove
            self.assertTrue(self.record(f"clock-{halfmove}", board=board))
            boards.append(board)
        black = self.board.copy()
        black.push_san("e4")
        self.assertTrue(self.record("black", board=black, uci="g8f6"))
        black_id = self.store.history()[0]["id"]
        self.assertTrue(self.store.set_active(black_id, False))
        # Recreate v1's combined EPD entries. Its deeper search at clock four
        # had no setback of its own and must remain available for inspection.
        db = self.store.db
        with db:
            db.execute("UPDATE samples SET entry=? WHERE game LIKE 'clock-%'", (original_id,))
            db.execute("DELETE FROM positions WHERE id NOT IN (?,?)", (original_id,black_id))
            db.execute("UPDATE samples SET previous_cp=NULL,reason='Deeper search' WHERE game='clock-4'")
            db.execute("""UPDATE positions SET pos=?,samples=3,latest=(SELECT id FROM samples WHERE game='clock-4')
                          WHERE id=?""", (self.board.epd(),original_id))
            db.execute("UPDATE positions SET pos=? WHERE id=?", (black.epd(),black_id))
            db.execute("DROP TABLE learning_settings")
            db.execute("DROP INDEX position_history")
            db.execute("PRAGMA user_version=1")
        self.store.close()
        self.assertTrue(self.store.retry(force=True), self.store.unavailable)
        history = self.store.history()
        self.assertEqual(len(history),4)
        self.assertEqual(sum(row["samples"] for row in history),4)
        self.assertEqual({row[0] for row in self.store.hints()}, {self.board.fen(),boards[0].fen()})
        last = next(row for row in history if row["id"] == original_id)
        self.assertEqual((last["fen"],last["inactive_reason"]), (boards[1].fen(),"Needs setback"))
        self.assertEqual(next(r for r in history if r["id"] == black_id)["inactive_reason"], "Disabled")
        self.assertFalse(self.record("p2", board=boards[1], depth=9, previous_cp=None))
        self.assertTrue(self.record("p2", board=boards[1], depth=5))
        self.assertEqual(len(self.store.hints()),3)
        self.assertEqual(self.store.db.execute("PRAGMA user_version").fetchone()[0],3)

    def test_damaged_v1_evidence_rolls_back_migration(self):
        self.assertTrue(self.record())
        b = self.board.copy()
        b.push_san("e4")
        self.assertTrue(self.record(board=b, uci="g8f6"))
        with self.store.db:
            self.store.db.execute("UPDATE positions SET pos=substr(pos,1,length(pos)-2)")
            self.store.db.execute("UPDATE samples SET move='invalid' WHERE entry=2")
            self.store.db.execute("PRAGMA user_version=1")
        self.store.close()
        original = self.store.path.read_bytes()
        self.assertFalse(self.store.retry(force=True))
        self.assertTrue(self.store.unavailable)
        self.assertEqual(self.store.path.read_bytes(), original)

    def test_invalid_transaction_files_are_left_untouched(self):
        self.assertTrue(self.record())
        self.store.close()
        paths = [self.store.path]
        for suffix in ("-journal","-wal","-shm"):
            path = Path(str(self.store.path) + suffix)
            path.write_bytes(b"unrecognized transaction data")
            paths.append(path)
        before = {p:p.read_bytes() for p in paths}
        self.assertFalse(self.store.retry(force=True))
        self.assertTrue(self.store.unavailable)
        self.assertEqual({p:p.read_bytes() for p in paths}, before)

    def test_changed_external_rows_invalidate_native_snapshot(self):
        self.assertTrue(self.record())
        self.assertTrue(self.store.hints())
        other = PositionLearning(self.folder)
        self.addCleanup(other.close)
        entry = other.history()[0]["id"]
        self.assertTrue(other.set_active(entry,False))
        self.assertEqual(self.store.hints(), [])
        self.assertTrue(other.set_active(entry,True))
        self.assertTrue(self.store.hints())
        for fen, uci in ((self.board.fen(), "z9z9"), (self.board.fen(), "e2e5"),
                         (self.board.fen(), "g1f3\n"), ("bad fen", "g1f3"),
                         (self.board.fen() + "\n", "g1f3")):
            with self.subTest(fen=fen, uci=uci):
                self.assertTrue(other.retry(force=True))
                with other.db:
                    other.db.execute("UPDATE samples SET fen=?,move=? WHERE entry=?", (fen,uci,entry))
                self.assertTrue(self.store.retry(force=True))
                self.assertEqual(self.store.hints(), [])
                self.assertTrue(self.store.unavailable)
                self.assertEqual(other.history(), [])
                self.assertTrue(other.unavailable)

    def test_recovers_prior_hint_after_writer_crashes_with_hot_journal(self):
        self.assertTrue(self.record())
        self.store.close()
        code = """
import os,sqlite3,sys
db = sqlite3.connect(sys.argv[1])
db.execute('PRAGMA cache_size=4')
db.execute('PRAGMA synchronous=FULL')
db.execute('BEGIN IMMEDIATE')
db.execute('UPDATE positions SET active=0')
db.executemany("INSERT INTO positions(pos,side) VALUES(?,0)",
               [(str(i)+'x'*600,) for i in range(300)])
os._exit(0)
"""
        subprocess.run([sys.executable,"-c",code,str(self.store.path)],check=True,timeout=10)
        journal = Path(str(self.store.path)+"-journal")
        self.assertEqual(journal.read_bytes()[:8],bytes.fromhex("d9d505f920a163d7"))
        self.assertTrue(self.store.retry(force=True),self.store.unavailable)
        self.assertEqual(self.store.hints(), [(self.board.fen(),"g1f3",6,20)])
        self.assertEqual(len(self.store.history()),1)


if __name__ == "__main__":
    unittest.main()
