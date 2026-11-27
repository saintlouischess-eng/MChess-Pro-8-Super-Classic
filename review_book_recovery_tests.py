"""Personal-book failure checks. All profile and database files are temporary."""
import json
from pathlib import Path
from queue import SimpleQueue
import sqlite3
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import chess

from classic import Classic
from user_book import UserBooks


class BookRecovery(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)
        self.db=self.folder/"opening-books.sqlite3"

    def launch(self,live=False):
        root=tk.Tk()
        root.withdraw()
        bridge=None if live else SimpleNamespace(events=SimpleQueue(),send=lambda *_:None,close=lambda:None)
        app=Classic(root,self.folder,bridge)
        app.prefs["sound"]=False
        self.addCleanup(app.close)
        root.update_idletasks()
        return app

    def test_recovered_game_plays_native_reply_with_damaged_personal_database(self):
        original=self.launch()
        original.mode="Monitor"
        original.push(chess.Move.from_uci("e2e4"))
        book=original.library.create("My repertoire")
        original.set_active_book(book)
        original.close()
        self.db.write_bytes(b"damaged personal book data")
        app=self.launch(live=True)
        self.assertEqual(app.board.peek().uci(),"e2e4")
        self.assertEqual(app.active_book,book)
        self.assertIn("Personal book unavailable",app.status_line())
        self.assertTrue(app.book_moves())
        with patch("classic.messagebox.showwarning") as warning:
            app.edit_book()
            self.assertIn(str(self.db),warning.call_args.args[1])
            app.toggle_learning()
            self.assertTrue(app.prefs["learning"])
        with patch("classic.messagebox.showinfo") as info:
            app.about()
            self.assertIn("Personal opening books",info.call_args.args[1])
        app.dismiss_splash()
        app.play_as(chess.WHITE)
        deadline=time.monotonic()+15
        while app.cursor<2:
            app.root.update()
            if app.failure:self.fail(app.failure)
            if time.monotonic()>deadline:self.fail("No native reply to e4")
            time.sleep(.01)
        self.assertTrue(app.board.is_valid())
        self.assertIsNone(app.book_trace[-1])
        app.close()
        self.assertEqual(self.db.read_bytes(),b"damaged personal book data")
        self.assertEqual(json.loads((self.folder/"settings.json").read_text())["active_book"],book)

    def test_existing_pending_lesson_survives_factory_only_session(self):
        app=self.launch()
        app.push(chess.Move.from_uci("d2d4"))
        app.end_result=("1-0","Black resigned 1-0")
        app.learning_due=(1,"1-0")
        app.close()
        self.db.write_bytes(b"damaged")
        recovered=self.launch()
        self.assertEqual(list(recovered.learning_due),[1,"1-0"])
        recovered.close()
        session=json.loads((self.folder/"session.json").read_text())
        self.assertEqual(session["learning_due"],[1,"1-0"])

    def test_transaction_files_preserved_and_mutations_report_failure(self):
        healthy=UserBooks(self.folder)
        healthy.close()
        paths=[self.db]
        for suffix in ("-journal","-wal","-shm"):
            path=Path(str(self.db)+suffix)
            path.write_bytes(b"transaction bytes: "+suffix.encode())
            paths.append(path)
        before={path:path.read_bytes() for path in paths}
        library=UserBooks(self.folder)
        self.assertTrue(library.unavailable)
        board=chess.Board()
        move=board.parse_san("d4")
        fallback=library.entries(1,board,[(move,6)])
        self.assertEqual([(r.move,r.grade,r.manual,r.learned) for r in fallback],[(move,6,None,None)])
        self.assertIsNone(library.entries(1,board,[(move,6)],include_factory=False)[0].grade)
        for change in (lambda:library.create("Test"),lambda:library.grade_moves(1,[(board,move)],7),
                       lambda:library.activate_lesson(1,1,False),lambda:library.record(1,"game",True,"1-0",None)):
            with self.assertRaises(sqlite3.OperationalError):change()
        library.close()
        self.assertEqual(before,{path:path.read_bytes() for path in paths})

    def test_exclusive_lock_falls_back_and_next_open_recovers_the_personal_grade(self):
        board=chess.Board()
        move=board.parse_san("e4")
        healthy=UserBooks(self.folder)
        healthy.grade_moves(1,[(board,move)],7)
        healthy.close()
        before=self.db.read_bytes()
        owner=sqlite3.connect(self.db)
        self.addCleanup(owner.close)
        owner.execute("BEGIN EXCLUSIVE")
        locked=UserBooks(self.folder)
        self.assertTrue(locked.unavailable)
        self.assertEqual(locked.entries(1,board,[(move,4)])[0].grade,4)
        locked.close()
        self.assertEqual(self.db.read_bytes(),before)
        owner.rollback()
        reopened=UserBooks(self.folder)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.unavailable,"")
        self.assertEqual(reopened.entries(1,board,[(move,4)])[0].grade,7)

    def test_incompatible_nonempty_database_is_never_reinitialized(self):
        owner=sqlite3.connect(self.db)
        owner.execute("CREATE TABLE other_content(value TEXT)")
        owner.commit()
        owner.close()
        before=self.db.read_bytes()
        library=UserBooks(self.folder)
        self.addCleanup(library.close)
        self.assertTrue(library.unavailable)
        self.assertEqual(self.db.read_bytes(),before)

    def test_lock_after_start_does_not_interrupt_opening_move_lookup(self):
        library=UserBooks(self.folder)
        self.addCleanup(library.close)
        owner=sqlite3.connect(self.db)
        self.addCleanup(owner.close)
        owner.execute("BEGIN EXCLUSIVE")
        board=chess.Board()
        move=board.parse_san("e4")
        rows=library.entries(1,board,[(move,6)])
        self.assertEqual([(row.move,row.grade) for row in rows],[(move,6)])
        self.assertTrue(library.unavailable)
        owner.rollback()
        library.retry(force=True)
        self.assertFalse(library.unavailable)
        library.grade_moves(1,[(board,move)],7)
        self.assertEqual(library.entries(1,board,[(move,6)])[0].grade,7)

    def test_process_crash_rolls_back_uncommitted_grade_and_learning_remains_writable(self):
        board=chess.Board()
        e4=board.parse_san("e4")
        initial=UserBooks(self.folder)
        initial.grade_moves(1,[(board,e4)],7)
        initial.close()
        # Force dirty pages to spill to the main database, then exit with its
        # rollback journal hot. The child deliberately skips all connection cleanup.
        code="""
import os, sqlite3, sys
db=sqlite3.connect(sys.argv[1])
db.execute('PRAGMA cache_size=4')
db.execute('PRAGMA cache_spill=ON')
db.execute('PRAGMA synchronous=FULL')
db.execute('BEGIN IMMEDIATE')
db.execute('UPDATE edits SET grade=1')
db.executemany('INSERT INTO edits VALUES(1, ?, ?, 2)',
               [(str(i)+'x'*600,'a2a4') for i in range(300)])
os._exit(0)
"""
        subprocess.run([sys.executable,"-c",code,str(self.db)],check=True,timeout=10)
        journal=Path(str(self.db)+"-journal")
        self.assertEqual(journal.read_bytes()[:8],bytes.fromhex("d9d505f920a163d7"))
        app=self.launch()
        books=app.library
        self.assertFalse(books.unavailable,books.unavailable)
        self.assertEqual(books.entries(1,board,[(e4,3)])[0].manual,7)
        self.assertEqual(len(books.edits(1)),1)
        move=board.parse_san("c4")
        books.grade_moves(1,[(board,move)],5)
        proposal=({"pos":board.epd(),"move":"d2d4"},4,[5,25,46,85])
        self.assertTrue(books.record(1,"post-crash",chess.WHITE,"1-0",proposal))
        app.close()
        again=UserBooks(self.folder)
        self.addCleanup(again.close)
        self.assertEqual(next(row.manual for row in again.entries(1,board,[(move,3)]) if row.move==move),5)
        self.assertEqual(again.history(1)[0]["game"],"post-crash")

    def test_live_wal_writer_allows_reads_and_subsequent_edits(self):
        board=chess.Board()
        move=board.parse_san("e4")
        initial=UserBooks(self.folder)
        initial.grade_moves(1,[(board,move)],3)
        initial.close()
        writer=sqlite3.connect(self.db)
        self.addCleanup(writer.close)
        self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
        writer.execute("UPDATE edits SET grade=6")
        writer.commit()
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE edits SET grade=1")
        reader=UserBooks(self.folder)
        self.addCleanup(reader.close)
        self.assertFalse(reader.unavailable,reader.unavailable)
        self.assertEqual(reader.entries(1,board,[(move,2)])[0].grade,6)
        with self.assertRaises(sqlite3.OperationalError):reader.grade_moves(1,[(board,move)],4)
        writer.rollback()
        reader.grade_moves(1,[(board,move)],4)
        self.assertEqual(reader.entries(1,board,[(move,2)])[0].grade,4)

    def test_unrecoverable_snapshot_leaves_database_and_valid_empty_journal_intact(self):
        self.db.write_bytes(b"damaged main database")
        journal=Path(str(self.db)+"-journal")
        journal.write_bytes(bytes(512))
        book=UserBooks(self.folder)
        self.addCleanup(book.close)
        self.assertTrue(book.unavailable)
        self.assertEqual(self.db.read_bytes(),b"damaged main database")
        self.assertEqual(journal.read_bytes(),bytes(512))

    def test_second_window_during_first_schema_creation_can_rejoin(self):
        competitors=[]
        create_schema=UserBooks.create_schema
        def start_second_window(first):
            self.assertEqual(self.db.stat().st_size,0)
            competitors.append(UserBooks(self.folder))
            self.assertTrue(competitors[0].unavailable)
            create_schema(first)
        with patch.object(UserBooks,"create_schema",start_second_window):
            first=UserBooks(self.folder)
        self.addCleanup(first.close)
        second=competitors[0]
        self.addCleanup(second.close)
        second.retry(force=True)
        self.assertFalse(second.unavailable)
        book=second.create("Second window")
        self.assertEqual(first.books()[book],"Second window")


if __name__=="__main__":
    unittest.main()
