"""Personal opening books and reversible, evaluation-based opening lessons."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
import json
import shutil
import sqlite3
import struct
import tempfile
import time

import chess


GRADES = ("0  Exclude from book", "1  Variety only", "2  Low", "3  Normal",
          "4  Preferred", "5  Strong", "6  Top", "7  Force")


def key(board):
    # Ignore move counters; keep side, castling and legally usable en passant.
    return board.epd(en_passant="legal")


@dataclass(frozen=True)
class Entry:
    move: chess.Move
    factory: int | None
    manual: int | None
    learned: int | None
    include_factory: bool = True

    @property
    def grade(self):
        for value in (self.manual, self.learned, self.factory if self.include_factory else None):
            if value is not None:
                return value
        return None


def parse_line(board, text):
    import re
    b = board.copy(stack=False)
    entries = []
    for token in re.sub(r"\b\d+\.(?:\.\.)?", " ", text).split():
        if token in ("*", "1-0", "0-1", "1/2-1/2"):
            break
        try:
            move = b.parse_san(token)
            if not move:
                raise ValueError("null move")
        except ValueError as exc:
            raise ValueError(f"Illegal or ambiguous move {token!r} at ply {len(entries)+1}.") from exc
        entries.append((b.copy(stack=False), move))
        b.push(move)
    if not entries:
        raise ValueError("Enter at least one legal move.")
    return entries


class BookBusy(sqlite3.OperationalError):
    pass


class CheckedProfileDatabase:
    """Validate the schema and any recovery files before SQLite opens a writable profile."""

    def transaction_files(self):
        files={}
        for suffix in ("","-journal","-wal","-shm"):
            try:stat=Path(str(self.path)+suffix).stat()
            except FileNotFoundError:continue
            files[suffix]=(stat.st_size,stat.st_mtime_ns)
        return files

    @staticmethod
    def check_sidecar(path,suffix):
        # SQLite treats unrecognized journal data as empty. Preserve an
        # unrecognized file rather than let recovery silently discard it.
        size=path.stat().st_size
        if not size:return
        with path.open("rb") as file:header=file.read(32)
        if suffix=="-journal":
            if header.startswith(bytes(8)):return  # unsynced or PERSIST journal
            if len(header)>=28 and header[:8]==bytes.fromhex("d9 d5 05 f9 20 a1 63 d7"):
                sector,page=struct.unpack(">II",header[20:28])
                if 32<=sector<=65536 and size>=sector and 512<=page<=65536 and not page&(page-1):return
        elif suffix=="-wal" and len(header)==32:
            magic,version,page=struct.unpack(">III",header[:12])
            if magic in (0x377f0682,0x377f0683) and version==3007000 and 512<=page<=65536 and not page&(page-1):
                words=struct.unpack(("<" if magic==0x377f0682 else ">")+"6I",header[:24])
                a=b=0
                for i in range(0,6,2):
                    a=(a+words[i]+b)&0xffffffff
                    b=(b+words[i+1]+a)&0xffffffff
                if (a,b)==struct.unpack(">II",header[24:]):return
        raise sqlite3.DatabaseError("Unrecognized SQLite transaction file: "+path.name)

    def check_recovery_copy(self,files):
        # A trial recovery only touches a private copy. The original is opened
        # through SQLite after its recovered pages and schema pass inspection.
        with tempfile.TemporaryDirectory(prefix="mcp8-profile-check-") as temp:
            copy=Path(temp)/self.path.name
            for suffix in files:
                if suffix=="-shm":
                    # Contains process locks and a disposable WAL index. SQLite
                    # reconstructs it from the copied WAL for this private run.
                    if files[suffix][0]%32768:raise sqlite3.DatabaseError("Unrecognized SQLite shared-memory file.")
                    continue
                target=Path(str(copy)+suffix)
                try:shutil.copyfile(Path(str(self.path)+suffix),target)
                except FileNotFoundError as exc:raise BookBusy("Database transaction changed during inspection.") from exc
            if files!=self.transaction_files():raise BookBusy("Database transaction changed during inspection.")
            for suffix in files:
                if suffix in ("-journal","-wal"):self.check_sidecar(Path(str(copy)+suffix),suffix)
            with closing(sqlite3.connect(copy)) as trial:
                self.validate(trial)
            if files!=self.transaction_files():raise BookBusy("Database transaction changed during inspection.")

    def existing_connection(self, timeout):
        files=self.transaction_files()
        if not files:return None
        if "" not in files:raise sqlite3.DatabaseError("Transaction files have no matching database.")
        if files[""][0]==0:raise BookBusy("The database is empty or being initialized.")
        uri=self.path.resolve().as_uri()
        if len(files)>1:self.check_recovery_copy(files)
        else:
            with closing(sqlite3.connect(uri+"?mode=ro&immutable=1",uri=True)) as check:
                self.validate(check)
        return sqlite3.connect(uri+"?mode=rw",uri=True,timeout=timeout)


class UserBooks(CheckedProfileDatabase):
    def __init__(self, folder):
        self.path = Path(folder) / "opening-books.sqlite3"
        self.db = None
        self.unavailable = ""
        self._cached_rows = {}
        self._retry_after = None
        self.try_open()

    def try_open(self):
        try:
            self.open()
            self.unavailable=""
            self._retry_after=None
        except (OSError, sqlite3.Error) as exc:
            self.disable(exc)

    def retry(self,force=False):
        if self._retry_after is not None and (force or time.monotonic()>=self._retry_after):
            self.try_open()

    @staticmethod
    def validate(db):
        status=db.execute("PRAGMA quick_check(1)").fetchone()
        if not status or status[0]!="ok":raise sqlite3.DatabaseError("Database integrity check failed.")
        if not db.execute("SELECT name FROM books WHERE id=1").fetchone():
            raise sqlite3.DatabaseError("The default personal book is missing.")
        db.execute("SELECT book,pos,move,grade FROM edits LIMIT 0")
        db.execute("SELECT id,book,game,side,pos,move,grade,scores,result,active,created FROM lessons LIMIT 0")

    def open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db=self.existing_connection(timeout=.5)
        if self.db is not None:
            self.db.execute("SELECT name FROM books WHERE id=1").fetchone()
        else:
            self.db=sqlite3.connect(self.path,timeout=.5)
            self.create_schema()
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")

    def create_schema(self):
        self.db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS books(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
            INSERT OR IGNORE INTO books(id,name) VALUES(1,'Personal');
            CREATE TABLE IF NOT EXISTS edits(
                book INTEGER NOT NULL REFERENCES books(id), pos TEXT NOT NULL, move TEXT NOT NULL,
                grade INTEGER NOT NULL CHECK(grade BETWEEN 0 AND 7), PRIMARY KEY(book,pos,move));
            CREATE TABLE IF NOT EXISTS lessons(
                id INTEGER PRIMARY KEY, book INTEGER NOT NULL REFERENCES books(id), game TEXT NOT NULL,
                side INTEGER NOT NULL, pos TEXT NOT NULL, move TEXT NOT NULL, grade INTEGER NOT NULL,
                scores TEXT NOT NULL, result TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(book,game,side));
            CREATE INDEX IF NOT EXISTS lesson_position ON lessons(book,pos,active,id);
            COMMIT;
        """)

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db=None

    def disable(self,exc):
        code=getattr(exc,"sqlite_errorcode",0)&255
        busy=isinstance(exc,BookBusy) or code in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED) or getattr(exc,"winerror",None) in (32,33)
        self.unavailable="The personal opening book is busy. Classic will retry." if busy else str(exc)
        self._retry_after=time.monotonic()+2 if busy else None
        self._cached_rows.clear()
        self.close()

    def require_personal(self):
        self.retry(force=True)
        if self.db is None:
            raise sqlite3.OperationalError("Personal opening books are unavailable. "+self.unavailable)

    @contextmanager
    def writing(self):
        self.require_personal()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield
        self._cached_rows.clear()

    def books(self):
        self.require_personal()
        return dict(self.db.execute("SELECT id,name FROM books ORDER BY name COLLATE NOCASE"))

    def create(self,name):
        name=name.strip()
        if not 1<=len(name)<=64:
            raise ValueError("Use a name between 1 and 64 characters.")
        with self.writing():
            if self.db.execute("SELECT 1 FROM books WHERE name=?", (name,)).fetchone():
                raise ValueError("A book already has that name.")
            return self.db.execute("INSERT INTO books(name) VALUES(?)",(name,)).lastrowid

    def grade_moves(self,book,records,grade):
        if grade is not None and (type(grade) is not int or not 0<=grade<=7):
            raise ValueError("Grade must be from 0 to 7.")
        with self.writing():
            for board,move in records:
                if move not in board.legal_moves:
                    raise ValueError(f"Illegal move {move.uci()}")
                args=(book,key(board),move.uci())
                if grade is None:
                    self.db.execute("DELETE FROM edits WHERE book=? AND pos=? AND move=?",args)
                else:
                    if grade==7:
                        self.db.execute("UPDATE edits SET grade=6 WHERE book=? AND pos=? AND grade=7 AND move<>?",args)
                    self.db.execute("INSERT INTO edits VALUES(?,?,?,?) ON CONFLICT(book,pos,move) DO UPDATE SET grade=excluded.grade", (*args,grade))

    def entries(self,book,board,factory,learn=True,include_factory=True):
        self.retry()
        if self.db is not None:
            try:
                return self.personal_entries(book,board,factory,learn,include_factory)
            except (sqlite3.DatabaseError,ValueError) as exc:
                self.disable(exc)
        return tuple(Entry(m,g,None,None,include_factory) for m,g in factory if m in board.legal_moves)

    def personal_entries(self,book,board,factory,learn,include_factory):
        pos=key(board)
        version=self.db.execute("PRAGMA data_version").fetchone()[0]
        cache_key=(book,board.epd(en_passant="xfen"),learn,include_factory,version)
        if cache_key in self._cached_rows:
            return self._cached_rows[cache_key]
        manual=dict(self.db.execute("SELECT move,grade FROM edits WHERE book=? AND pos=?", (book,pos)))
        learned=dict(self.db.execute("SELECT move,grade FROM lessons WHERE book=? AND pos=? AND active=1 ORDER BY id",(book,pos))) if learn else {}
        base={m.uci():g for m,g in factory}
        rows=[]
        for uci in dict.fromkeys((*base,*manual,*learned)):
            m=chess.Move.from_uci(uci)
            if m in board.legal_moves:
                rows.append(Entry(m,base.get(uci),manual.get(uci),learned.get(uci),include_factory))
        rows.sort(key=lambda e:e.grade if e.grade is not None else -1,reverse=True)
        # The DOS panel shows the current and preceding positions together.
        if len(self._cached_rows)>=2:
            del self._cached_rows[next(iter(self._cached_rows))]
        self._cached_rows[cache_key]=tuple(rows)
        return self._cached_rows[cache_key]

    def history(self,book):
        self.require_personal()
        return self.db.execute("SELECT * FROM lessons WHERE book=? ORDER BY id DESC",(book,)).fetchall()

    def edits(self,book):
        self.require_personal()
        return self.db.execute("SELECT pos,move,grade FROM edits WHERE book=? ORDER BY rowid DESC",(book,)).fetchall()

    def activate_lesson(self,book,lesson_id,enabled):
        with self.writing():
            self.db.execute("UPDATE lessons SET active=? WHERE book=? AND id=?",(int(enabled),book,lesson_id))

    def record(self,book,game,side,result,proposal):
        self.require_personal()
        event,grade,scores=proposal
        pos,move=event["pos"],event["move"]
        b=chess.Board(pos+" 0 1")
        if chess.Move.from_uci(move) not in b.legal_moves:return False
        with self.writing():
            if self.db.execute("SELECT 1 FROM edits WHERE book=? AND pos=? AND move=?",(book,pos,move)).fetchone():
                return False
            previous=self.db.execute("SELECT grade FROM lessons WHERE book=? AND pos=? AND move=? AND active=1 ORDER BY id DESC LIMIT 1",
                                     (book,pos,move)).fetchone()
            if previous and previous[0]==grade:return False
            insert=self.db.execute("""INSERT INTO lessons(book,game,side,pos,move,grade,scores,result)
                VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(book,game,side) DO NOTHING""",
                (book,game,int(side),pos,move,grade,json.dumps(scores),result))
            return insert.rowcount==1


def lesson_for(trace,start,side,book):
    """Consider the first sustained exit on this side. All scores are mover-relative."""
    if start.fen()!=chess.STARTING_FEN:return None
    offset=0 if side else 1
    previous=None
    samples=[]
    for event in trace[offset::2]:
        if not event or event.get("book")!=book:return None
        if event["kind"]=="book":
            previous=event
            samples.clear()
            continue
        if event["kind"]!="search" or event.get("score") is None:return None
        samples.append(event)
        if len(samples)==4:break
    if len(samples)!=4:return None
    scores=[e["score"] for e in samples]
    first,last=scores[0],scores[-1]
    # Hirsch published the direction of these tests, but not the numerical
    # settings. These reconstruction values are centipawns from Super's side.
    exit_ceiling, bad_finish, exit_floor, good_finish=(35,-65,-15,65) if side else (20,-80,-35,45)
    if previous and first<=exit_ceiling and last<=bad_finish and last<=first-65:
        return previous,0,scores
    deltas=[b-a for a,b in zip(scores,scores[1:])]
    if first>=exit_floor and last>=good_finish and last-first>=40 and min(deltas)>=-20 and sum(d>=0 for d in deltas)>=2:
        return samples[0],4,scores
    return None
