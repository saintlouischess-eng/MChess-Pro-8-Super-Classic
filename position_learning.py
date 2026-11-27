"""Classic's shared position experience. Scores are relative to the side to move."""
from contextlib import closing
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
import sqlite3
import time
from types import MappingProxyType

import chess
import chess.engine

from user_book import BookBusy, CheckedProfileDatabase


DEFAULT_CAPACITY_PER_COLOR = 4096
MIN_CAPACITY_PER_COLOR = 1
MAX_CAPACITY_PER_COLOR = 65536
MAX_SAVED_PER_COLOR = 2**31 - 1
_DEFER_HINTS_ABOVE = 2048
_CURRENT_SAVED = object()
_APPLICATION_ID = 0x4D43504C  # MCPL
_SCHEMA_VERSION = 3
_CAPACITY_SCHEMA = (
    f"""CREATE TABLE learning_settings (
        id INTEGER PRIMARY KEY CHECK(id=1),
        capacity INTEGER NOT NULL CHECK(typeof(capacity)='integer' AND
            capacity BETWEEN {MIN_CAPACITY_PER_COLOR} AND {MAX_CAPACITY_PER_COLOR}),
        saved INTEGER NOT NULL DEFAULT 0 CHECK(typeof(saved)='integer' AND
            (saved=0 OR saved BETWEEN capacity AND {MAX_SAVED_PER_COLOR})),
        white_pruned INTEGER NOT NULL DEFAULT 0 CHECK(white_pruned>=0),
        black_pruned INTEGER NOT NULL DEFAULT 0 CHECK(black_pruned>=0),
        retired_id_ceiling INTEGER NOT NULL DEFAULT 0 CHECK(retired_id_ceiling>=0))""",
    f"INSERT INTO learning_settings(id,capacity) VALUES(1,{DEFAULT_CAPACITY_PER_COLOR})",
    "CREATE INDEX position_history ON positions(latest)",
)
_CREATE = (
    """CREATE TABLE positions (
        id INTEGER PRIMARY KEY, pos TEXT NOT NULL UNIQUE, side INTEGER NOT NULL CHECK(side IN (0,1)),
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), inactive_reason TEXT NOT NULL DEFAULT '',
        latest INTEGER REFERENCES samples(id), samples INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE samples (
        id INTEGER PRIMARY KEY, entry INTEGER NOT NULL REFERENCES positions(id), game TEXT NOT NULL,
        fen TEXT NOT NULL, move TEXT NOT NULL, depth INTEGER NOT NULL, nodes INTEGER NOT NULL,
        score INTEGER NOT NULL, previous_cp INTEGER, raw_score INTEGER, previous_raw INTEGER,
        reason TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(entry,game))""",
    "CREATE INDEX color_slots ON positions(side,active,latest)",
) + _CAPACITY_SCHEMA
_HISTORY = """SELECT p.id,p.pos,p.side,p.active,p.inactive_reason,p.samples,
                     s.fen,s.move,s.depth,s.nodes,s.score,s.previous_cp,s.raw_score,s.previous_raw,
                     s.game,s.reason,s.created
              FROM positions p JOIN samples s ON s.id=p.latest"""


def position_key(board):
    """Match Super's native position identity, including its reversible halfmove count."""
    return board.fen(en_passant="legal").rsplit(" ", 1)[0]


def _raw_matches(cp, raw):
    return (raw is None or
            (type(raw) is int and abs(raw) <= 19700 and
             (abs(raw) // 2) * (-1 if raw < 0 else 1) == cp))


def sample_cp(board, played_move, exact_info):
    """Accept one exact Super iteration for the legal move played, in centipawns.

    The caller supplies a per-search sample matched to the completed UCI bestmove.
    An aggregate UCI result is not evidence of a single completed iteration.
    """
    if not isinstance(exact_info, dict) or type(board) is not chess.Board or board.chess960:
        return None
    depth, nodes = exact_info.get("depth"), exact_info.get("nodes")
    pv, score = exact_info.get("pv"), exact_info.get("score")
    if (type(depth) is not int or not 4 <= depth <= 30 or
            type(nodes) is not int or not 1 <= nodes < 2**63 or
            exact_info.get("lowerbound") or exact_info.get("upperbound") or
            exact_info.get("tbhits") or exact_info.get("multipv", 1) != 1 or
            not pv or pv[0] != played_move or not isinstance(score, chess.engine.PovScore) or
            not board.is_valid() or played_move not in board.legal_moves):
        return None
    cp = score.pov(board.turn).score()
    if type(cp) is not int or abs(cp) > 9850 or not _raw_matches(cp, exact_info.get("raw_score")):
        return None
    if (board.halfmove_clock >= 80 or board.halfmove_clock + depth >= 100 or board.is_repetition(2) or
            board.is_insufficient_material()):
        return None
    successor = board.copy()
    successor.push(played_move)
    if successor.is_repetition(2) or successor.is_game_over():
        return None
    return cp


def _score_drop(cp, previous_cp, raw, previous_raw):
    if previous_cp is None:
        return False
    # gamemove.zig uses signed half-centipawns. UCI cp alone loses the low bit.
    sc = raw if raw is not None else 2 * cp
    bx = previous_raw if previous_raw is not None else 2 * previous_cp
    return bx - sc > 0x3A and (sc < 0xFC or sc + sc // 5 < bx)


def _checked_hint(row, verified_move=None):
    """Validate restored data before sending a line to UCI or drawing a learned move."""
    fen, uci, depth, cp = (row[k] for k in ("fen","move","depth","score"))
    nodes, previous_cp = row["nodes"], row["previous_cp"]
    # Reuse a prior legality check only for the same key, canonical FEN, move and side.
    if verified_move != (row["pos"], fen, uci, row["side"]):
        board = chess.Board(fen)
        move = board.parse_uci(uci)
        if (not board.is_valid() or fen != board.fen(en_passant="legal") or
                not move or move.uci() != uci or row["pos"] != fen.rsplit(" ",1)[0] or
                row["side"] != int(board.turn)):
            raise ValueError("Invalid learned-position evidence in database.")
    if (type(depth) is not int or not 4 <= depth <= 30 or
            type(cp) is not int or abs(cp) > 9850 or type(nodes) is not int or nodes < 1 or
            (previous_cp is not None and (type(previous_cp) is not int or abs(previous_cp) > 9850))):
        raise ValueError("Invalid learned-position evidence in database.")
    return (fen, uci, depth, cp)


_ACTIVE_ROWS = """
    SELECT p.id,p.pos,p.side,s.fen,s.move,s.depth,s.score,s.nodes,s.previous_cp
    FROM positions p LEFT JOIN samples s ON s.id=p.latest AND s.entry=p.id
    WHERE p.active=1 ORDER BY p.side,p.active,p.latest"""


def _active_rows(rows, previous_checks):
    active = ({}, {})
    checked = {}
    for row in rows:
        entry, pos, side = row["id"], row["pos"], row["side"]
        hint = _checked_hint(row, previous_checks.get(entry))
        checked[entry] = (pos, hint[0], hint[1], side)
        active[side][entry] = hint
    return active, checked


def _hint_tuple(active):
    black, white = active
    return tuple(chain(reversed(white.values()), reversed(black.values())))


def _busy_error(exc):
    code = getattr(exc, "sqlite_errorcode", 0) & 255
    return (isinstance(exc, BookBusy) or code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
            or getattr(exc, "winerror", None) in (32, 33))


@dataclass(frozen=True, eq=False, slots=True)
class ResolvedPositionHints:
    entries: tuple
    error: str = ""
    busy: bool = False
    _origin: object = field(default=None, repr=False)
    _active: tuple = field(default=(), repr=False)
    _checked: dict = field(default_factory=dict, repr=False)


@dataclass(frozen=True, eq=False, slots=True)
class DeferredPositionHints:
    """A worker can resolve this read-only request without touching the window's connection."""
    path: Path
    _key: tuple = field(repr=False)
    _previous_checks: MappingProxyType = field(repr=False)
    _origin: object = field(default_factory=object, repr=False)

    def resolve(self):
        try:
            uri = self.path.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.1)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA query_only=ON")
                db.execute("BEGIN")
                if (db.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID or
                        db.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA_VERSION):
                    raise sqlite3.DatabaseError("Unrecognized position-learning database or schema version.")
                rows = db.execute(_ACTIVE_ROWS).fetchall()
            # Release SQLite's reader lock before checking chess legality on thousands of FENs.
            active, checked = _active_rows(rows, self._previous_checks)
            return ResolvedPositionHints(_hint_tuple(active), _origin=self._origin, _active=active, _checked=checked)
        except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError) as exc:
            return ResolvedPositionHints((), str(exc) or type(exc).__name__, _busy_error(exc), self._origin)


class PositionLearning(CheckedProfileDatabase):
    """One SQLite connection per Classic window, shared by profile and independent of books."""

    def __init__(self, folder):
        self.path = Path(folder) / "position-learning.sqlite3"
        self.db = None
        self.unavailable = ""
        self.limits_error = ""
        self._retry_at = None
        self._hint_key = None
        self._hint_rows = ()
        self._verified_moves = {}
        self._active_key = None
        self._active_hints = ({}, {})
        self._counts_key = None
        self._pending_hints = None
        self.retry(force=True)

    @property
    def busy(self):
        """Whether temporary file or SQLite contention has scheduled a retry."""
        return self._retry_at is not None

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        self._hint_key = None
        self._hint_rows = ()
        self._verified_moves.clear()
        self._active_hints = ({}, {})
        self._active_key = self._counts_key = None
        self._pending_hints = None
        self._retry_at = None

    def _failed(self, exc):
        self.close()
        self.unavailable = str(exc)
        if _busy_error(exc):
            self._retry_at = time.monotonic() + 1

    @staticmethod
    def validate(db):
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if (db.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID or
                version not in (1, 2, _SCHEMA_VERSION)):
            raise sqlite3.DatabaseError("Unrecognized position-learning database or schema version.")
        if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("Position-learning database integrity check failed.")
        db.execute(_HISTORY + " LIMIT 0")
        if version == _SCHEMA_VERSION:
            PositionLearning._read_limits(db)

    @staticmethod
    def _read_limits(db):
        row = db.execute("SELECT capacity,saved FROM learning_settings WHERE id=1").fetchone()
        if row is None or PositionLearning._invalid_limits(*row):
            raise sqlite3.DatabaseError("Invalid position-learning limits.")
        return tuple(row)

    @staticmethod
    def _invalid_limits(active, saved):
        if type(active) is not int or not MIN_CAPACITY_PER_COLOR <= active <= MAX_CAPACITY_PER_COLOR:
            return f"Active capacity must be between {MIN_CAPACITY_PER_COLOR:,} and {MAX_CAPACITY_PER_COLOR:,} per side."
        if type(saved) is not int or not (saved == 0 or active <= saved <= MAX_SAVED_PER_COLOR):
            return f"Saved capacity must be 0 (unlimited), or between the active capacity and {MAX_SAVED_PER_COLOR:,}."
        return ""

    def retry(self, force=False):
        if self.db is not None:
            return True
        if not force and (self._retry_at is None or time.monotonic() < self._retry_at):
            return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.db = self.existing_connection(timeout=0.1)
            if self.db is None:
                self.db = sqlite3.connect(self.path, timeout=0.1)
                with self.db:
                    self.db.execute("BEGIN IMMEDIATE")
                    # A concurrent opener may have created the schema while we waited.
                    if (self.db.execute("PRAGMA application_id").fetchone()[0] == 0 and
                            not self.db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()):
                        for statement in _CREATE:
                            self.db.execute(statement)
                        self.db.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                        self.db.execute(f"PRAGMA user_version={_SCHEMA_VERSION}")
                self.validate(self.db)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys=ON")
            if self.db.execute("PRAGMA user_version").fetchone()[0] < _SCHEMA_VERSION:
                self._migrate()
            self.db.execute("SELECT 1 FROM positions LIMIT 1")
            self._connection_token = object()
            self.unavailable = ""
            self._retry_at = None
            return True
        except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError) as exc:
            self._failed(exc)
            return False

    def _migrate_clocks(self):
        """Split v1's four-field keys using the actual FEN of each preserved observation."""
        for row in self.db.execute("SELECT * FROM positions ORDER BY id").fetchall():
            samples = self.db.execute("SELECT * FROM samples WHERE entry=? ORDER BY id", (row["id"],)).fetchall()
            if not samples or len(samples) != row["samples"] or samples[-1]["id"] != row["latest"]:
                raise sqlite3.DatabaseError("Incomplete position-learning evidence.")
            contexts = {}
            for sample in samples:
                fen = sample["fen"]
                pos = fen.rsplit(" ", 1)[0]
                if fen.rsplit(" ", 2)[0] != row["pos"]:
                    raise sqlite3.DatabaseError("Mismatched position-learning evidence.")
                _checked_hint(dict(sample, pos=pos, side=row["side"]))
                contexts.setdefault(pos, []).append(sample)
            for pos, observations in contexts.items():
                latest = observations[-1]["id"]
                state = row["inactive_reason"]
                if state != "Disabled" and not any(_score_drop(
                        s["score"], s["previous_cp"], s["raw_score"], s["previous_raw"]) for s in observations):
                    state = "Needs setback"
                values = (pos, int(not state), state, latest, len(observations))
                if latest == row["latest"]:
                    self.db.execute("""
                        UPDATE positions SET pos=?,active=?,inactive_reason=?,latest=?,samples=? WHERE id=?
                        """, (*values, row["id"]))
                else:
                    entry = self.db.execute("""
                        INSERT INTO positions(pos,active,inactive_reason,latest,samples,side)
                        VALUES(?,?,?,?,?,?)""", (*values, row["side"])).lastrowid
                    self.db.executemany("UPDATE samples SET entry=? WHERE id=?",
                                        [(entry, s["id"]) for s in observations])

    def _migrate(self):
        """Upgrade legacy clocks, settings and indexes together; failed upgrades preserve the original."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version == _SCHEMA_VERSION:
                return  # Another window finished the upgrade.
            if version not in (1, 2) or self.db.execute("PRAGMA foreign_key_check").fetchone():
                raise sqlite3.DatabaseError("Unrecognized schema or broken references in position-learning evidence.")
            if version == 1:
                self._migrate_clocks()
            for statement in _CAPACITY_SCHEMA:
                self.db.execute(statement)
            for side in (0, 1):
                self._keep_newest(side, DEFAULT_CAPACITY_PER_COLOR)
                self._restore_retired(side, DEFAULT_CAPACITY_PER_COLOR)
            self.db.execute(f"PRAGMA user_version={_SCHEMA_VERSION}")

    @property
    def capacity(self):
        """Read the profile's current per-side setting, including other windows' edits."""
        if self.retry():
            try:
                return self._read_limits(self.db)[0]
            except sqlite3.Error as exc:
                self._failed(exc)
        return DEFAULT_CAPACITY_PER_COLOR

    def set_capacity(self, count):
        """Resize active search slots while preserving the profile's saved limit."""
        return self.set_limits(count, _CURRENT_SAVED)

    def _limits_plan(self, active, saved):
        error = self._invalid_limits(active, saved)
        plan = dict(valid=False, error=error, prune_white=0, prune_black=0, prune=0)
        if error:
            return plan
        if saved:
            rows = self.db.execute("""SELECT side,count(*),sum(inactive_reason='Disabled')
                                      FROM positions GROUP BY side""")
            for side, total, disabled in rows:
                color = "white" if side else "black"
                if disabled > saved:
                    plan["error"] = (f"{color.title()} has {disabled:,} manually disabled positions. "
                                     "Choose a larger saved limit or re-enable entries first.")
                    return plan
                plan["prune_" + color] = max(0, total - saved)
        plan["prune"] = plan["prune_white"] + plan["prune_black"]
        plan["guard"] = (self._connection_token, self.db.execute("PRAGMA data_version").fetchone()[0],
                         self.db.total_changes, active, saved)
        plan["valid"] = True
        return plan

    def preview_limits(self, active, saved):
        """Report exact deletion counts for the current read snapshot without modifying it."""
        try:
            if self.retry():
                with self.db:
                    self.db.execute("BEGIN")
                    current = self._read_limits(self.db)
                    return dict(self._limits_plan(active, saved), current_limits=current)
        except sqlite3.Error as exc:
            self._failed(exc)
        return dict(valid=False, error=self.unavailable, prune_white=0, prune_black=0, prune=0)

    def set_limits(self, active, saved=0, *, max_prune=None, guard=None):
        """Apply both limits atomically. A preview guard rejects stale deletion consent."""
        self.limits_error = ""
        if not self.retry():
            self.limits_error = self.unavailable
            return False
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                previous, previous_saved = self._read_limits(self.db)
                if saved is _CURRENT_SAVED:
                    saved = previous_saved
                plan = self._limits_plan(active, saved)
                if not plan["valid"]:
                    self.limits_error = plan["error"]
                    return False
                if ((guard is not None and guard != plan["guard"]) or
                        (max_prune is not None and plan["prune"] > max_prune)):
                    self.limits_error = "The position database changed. Review the current limits again."
                    return False
                if (previous, previous_saved) == (active, saved):
                    return True
                self.db.execute("UPDATE learning_settings SET capacity=?,saved=? WHERE id=1", (active, saved))
                for side in (0, 1):
                    if active < previous:
                        self._keep_newest(side, active)
                    prune = plan["prune_white" if side else "prune_black"]
                    if prune:
                        self._prune(side, prune)
                    if active > previous:
                        self._restore_retired(side, active)
            return True
        except sqlite3.Error as exc:
            self._failed(exc)
            self.limits_error = str(exc)
            return False

    def _prune(self, side, count, collect=False):
        """Remove the oldest unprotected inactive entries first, then the oldest active ones."""
        db = self.db
        db.execute("CREATE TEMP TABLE IF NOT EXISTS prune_ids(id INTEGER PRIMARY KEY)")
        db.execute("DELETE FROM prune_ids")
        selected = db.execute("""INSERT INTO prune_ids SELECT id FROM positions
                                 WHERE side=? AND inactive_reason!='Disabled'
                                 ORDER BY active,latest LIMIT ?""", (side, count)).rowcount
        if not selected:
            return False  # All saved slots are manually protected.
        if selected != count:
            raise sqlite3.DatabaseError("Insufficient unprotected positions to apply the saved limit.")
        removed = db.execute("""SELECT p.id,p.active FROM prune_ids r
                                JOIN positions p ON p.id=r.id""").fetchall() if collect else True
        column = "white_pruned" if side else "black_pruned"
        db.execute(f"""UPDATE learning_settings SET {column}={column}+?,
                       retired_id_ceiling=max(retired_id_ceiling,(SELECT max(id) FROM prune_ids)) WHERE id=1""",
                   (count,))
        # The latest pointer and samples.entry form a foreign-key cycle.
        db.execute("UPDATE positions SET latest=NULL WHERE id IN (SELECT id FROM prune_ids)")
        db.execute("DELETE FROM samples WHERE entry IN (SELECT id FROM prune_ids)")
        db.execute("DELETE FROM positions WHERE id IN (SELECT id FROM prune_ids)")
        return removed

    def _restore_retired(self, side, count):
        """Fill free slots from the most recently observed capacity retirements."""
        used = self.db.execute("SELECT count(*) FROM positions WHERE side=? AND active=1", (side,)).fetchone()[0]
        if used < count:
            self.db.execute("""
                UPDATE positions SET active=1,inactive_reason=''
                WHERE id IN (SELECT id FROM positions WHERE side=? AND active=0 AND inactive_reason='Capacity'
                             ORDER BY latest DESC LIMIT ?)""", (side, count - used))

    def _keep_newest(self, side, count):
        """Retire older active positions, preserving their evidence for review."""
        self.db.execute("""
            UPDATE positions SET active=0, inactive_reason='Capacity'
            WHERE id IN (SELECT id FROM positions WHERE side=? AND active=1
                         ORDER BY latest DESC LIMIT -1 OFFSET ?)
            """, (side, count))

    def _change_key(self):
        return (self.db.execute("PRAGMA data_version").fetchone()[0], self.db.total_changes)

    def _slot_counts(self, key):
        if key != self._counts_key:
            counts = [[0, 0], [0, 0]]
            for side, total, active in self.db.execute("SELECT side,count(*),sum(active) FROM positions GROUP BY side"):
                counts[side] = [total, active]
            self._counts = counts
            self._counts_key = key
        return self._counts

    def _activate_record(self, key, side, pos, current):
        """Reserve space for a new or reactivated entry inside the record transaction."""
        capacity, saved = self._read_limits(self.db)
        total, active = self._slot_counts(key)[side]
        removed = []
        if current is None and saved and total >= saved:
            pruned = self._prune(side, 1, collect=True)
            if not pruned:
                return None
            pruned_id, was_active = pruned[0]
            removed.append(pruned_id)
            total -= 1
            active -= was_active
        if active >= capacity:
            oldest = self.db.execute("""SELECT id FROM positions WHERE side=? AND active=1
                                        ORDER BY latest LIMIT 1""", (side,)).fetchone()[0]
            self.db.execute("UPDATE positions SET active=0,inactive_reason='Capacity' WHERE id=?", (oldest,))
            removed.append(oldest)
            active -= 1
        if current is None:
            # A stale review window must never apply a change to a reused entry ID.
            entry = self.db.execute("""
                INSERT INTO positions(id,pos,side)
                SELECT 1+max(retired_id_ceiling,(SELECT coalesce(max(id),0) FROM positions)),?,?
                FROM learning_settings WHERE id=1""", (pos, side)).lastrowid
            total += 1
        else:
            entry = current["id"]
            self.db.execute("UPDATE positions SET active=1,inactive_reason='' WHERE id=?", (entry,))
        return entry, removed, (total, active + 1)

    def record(self, game_id, board, played_move, exact_info, previous_cp=None, previous_raw=None):
        """Learn at a setback, or refine an existing position with superior independent evidence."""
        cp = sample_cp(board, played_move, exact_info)
        if (cp is None or not isinstance(game_id, str) or not game_id.strip() or
                (previous_cp is not None and (type(previous_cp) is not int or abs(previous_cp) > 9850)) or
                not _raw_matches(previous_cp, previous_raw)):
            return False
        if not self.retry():
            return False
        pos, side, uci = position_key(board), int(board.turn), played_move.uci()
        depth, nodes, raw = exact_info["depth"], exact_info["nodes"], exact_info.get("raw_score")
        drop = _score_drop(cp, previous_cp, raw, previous_raw)
        try:
            if not drop and not self.db.execute("SELECT 1 FROM positions WHERE pos=?", (pos,)).fetchone():
                return False
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                key = self._change_key()
                current = self.db.execute(_HISTORY + " WHERE p.pos=?", (pos,)).fetchone()
                if current:
                    entry = current["id"]
                    if self.db.execute("SELECT 1 FROM samples WHERE entry=? AND game=?", (entry,game_id)).fetchone():
                        return False
                    if current["inactive_reason"] == "Needs setback":
                        if not drop:
                            return False
                        reason = "Score drop"
                    elif depth > current["depth"]:
                        reason = "Deeper search"
                    elif depth == current["depth"] and uci == current["move"] and nodes > current["nodes"]:
                        reason = "Corroborated move"
                    else:
                        return False
                else:
                    if not drop:
                        return False
                    reason = "Score drop"
                removed, updated_counts = (), None
                adds_active = current is None or current["inactive_reason"] in ("Capacity", "Needs setback")
                if adds_active:
                    reserved = self._activate_record(key, side, pos, current)
                    if reserved is None:
                        return False
                    entry, removed, updated_counts = reserved
                fen = board.fen(en_passant="legal")
                sample = self.db.execute("""
                    INSERT INTO samples(entry,game,fen,move,depth,nodes,score,previous_cp,raw_score,previous_raw,reason)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (entry, game_id, fen, uci, depth, nodes, cp,
                     previous_cp, raw, previous_raw, reason)).lastrowid
                self.db.execute("UPDATE positions SET latest=?, samples=samples+1 WHERE id=?", (sample, entry))
                after = (key[0], self.db.total_changes)
            if self._counts_key == key:
                if updated_counts is not None:
                    self._counts[side] = updated_counts
                self._counts_key = after
            if self._active_key == key:
                hints = self._active_hints[side]
                for old_id in removed:
                    hints.pop(old_id, None)
                    self._verified_moves.pop(old_id, None)
                if adds_active or current["active"]:
                    hints.pop(entry, None)
                    hints[entry] = (fen, uci, depth, cp)
                    self._verified_moves[entry] = (pos, fen, uci, side)
                self._active_key = after
            return True
        except sqlite3.Error as exc:
            self._failed(exc)
            return False

    def _snapshot_for_key(self, key):
        if key != self._active_key:
            # Other windows (or raw SQLite writes) may change an observation in place.
            self._active_hints, self._verified_moves = _active_rows(self.db.execute(_ACTIVE_ROWS), self._verified_moves)
            self._active_key = key
        if key != self._hint_key:
            self._hint_rows = _hint_tuple(self._active_hints)
            self._hint_key = key
        self._pending_hints = None
        return self._hint_rows

    def search_snapshot(self):
        """Keep a large cold or externally changed database off the UI thread."""
        if not self.retry():
            return ()
        try:
            key = self._change_key()
            if self._active_key != key:
                if self._pending_hints is not None and self._pending_hints._key == key:
                    return self._pending_hints
                # The color_slots index bounds this check even with a large inactive archive.
                size = 0
                for side in (0, 1):
                    size += self.db.execute("""SELECT count(*) FROM (SELECT id FROM positions
                                               WHERE side=? AND active=1 LIMIT ?)""",
                                            (side, _DEFER_HINTS_ABOVE + 1 - size)).fetchone()[0]
                    if size > _DEFER_HINTS_ABOVE:
                        self._pending_hints = DeferredPositionHints(
                            self.path, key, MappingProxyType(self._verified_moves.copy()))
                        return self._pending_hints
            return self._snapshot_for_key(key)
        except (sqlite3.Error, ValueError, TypeError, AttributeError) as exc:
            self._failed(exc)
            return ()

    def adopt_snapshot(self, request, payload):
        """Adopt complete worker-built caches only while the original database revision is current."""
        if self.db is None or self._pending_hints is not request or payload._origin is not request._origin:
            return False
        try:
            if self._change_key() != request._key:
                self._pending_hints = None
                return False
            if payload.error:
                self._failed(BookBusy(payload.error) if payload.busy else sqlite3.DatabaseError(payload.error))
                return False
            self._active_hints, self._verified_moves = payload._active, payload._checked
            self._hint_rows = payload.entries
            self._active_key = self._hint_key = request._key
            self._pending_hints = None
            return True
        except sqlite3.Error as exc:
            self._failed(exc)
            return False

    def hint_snapshot(self, limit=None):
        """Synchronous immutable hints for review and tests, newest first per side."""
        if not self.retry():
            return ()
        try:
            rows = self._snapshot_for_key(self._change_key())
            if limit is None:
                return rows
            limit = max(0, limit)
            white_count = len(self._active_hints[1])
            return rows[:min(limit, white_count)] + rows[white_count:white_count + limit]
        except (sqlite3.Error, ValueError, TypeError, AttributeError) as exc:
            self._failed(exc)
            return ()

    def hints(self, limit=None):
        return list(self.hint_snapshot(limit))

    def stats(self):
        """Inventory and SQLite allocation for the review window, without loading chess boards."""
        if not self.retry():
            return {}
        try:
            row = self.db.execute("""
                WITH totals AS (
                    SELECT count(*) AS total,coalesce(sum(samples),0) AS samples,
                           count(*) FILTER (WHERE side=1) AS white_saved,
                           count(*) FILTER (WHERE side=0) AS black_saved,
                           count(*) FILTER (WHERE side=1 AND active=1) AS white_active,
                           count(*) FILTER (WHERE side=0 AND active=1) AS black_active,
                           count(*) FILTER (WHERE side=1 AND inactive_reason='Disabled') AS white_disabled,
                           count(*) FILTER (WHERE side=0 AND inactive_reason='Disabled') AS black_disabled,
                           count(*) FILTER (WHERE inactive_reason='Capacity') AS retired,
                           count(*) FILTER (WHERE inactive_reason='Needs setback') AS needs_setback
                    FROM positions)
                SELECT capacity,saved AS saved_capacity,white_pruned,black_pruned,
                       white_pruned+black_pruned AS pruned,white_active+black_active AS active,
                       white_disabled+black_disabled AS disabled,totals.*,
                       page_size*page_count AS database_bytes,page_size*freelist_count AS reusable_bytes
                FROM learning_settings,totals,pragma_page_size,pragma_page_count,pragma_freelist_count
                WHERE id=1""").fetchone()
            if row is None:
                raise sqlite3.DatabaseError("Position-learning limits are missing.")
            result = dict(row)
            result["file_bytes"] = self.path.stat().st_size
            return result
        except (sqlite3.Error, OSError) as exc:
            self._failed(exc)
            return {}

    def history(self, limit=-1, offset=0):
        if not self.retry():
            return []
        try:
            rows = self.db.execute(_HISTORY + " ORDER BY p.latest DESC LIMIT ? OFFSET ?", (limit,offset)).fetchall()
            for row in rows:
                _checked_hint(row)
            return rows
        except (sqlite3.Error, ValueError, TypeError, AttributeError) as exc:
            self._failed(exc)
            return []

    def evidence(self, entry_id):
        if not self.retry():
            return []
        try:
            return self.db.execute("SELECT * FROM samples WHERE entry=? ORDER BY id DESC", (entry_id,)).fetchall()
        except sqlite3.Error as exc:
            self._failed(exc)
            return []

    def set_active(self, entry_id, enabled):
        """The user's disable survives future searches at the same position."""
        if not self.retry():
            return False
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                row = self.db.execute("SELECT side,active FROM positions WHERE id=?", (entry_id,)).fetchone()
                if row is None:
                    return False
                if bool(enabled) and not row["active"]:
                    self._keep_newest(row["side"], self._read_limits(self.db)[0] - 1)
                self.db.execute("UPDATE positions SET active=?,inactive_reason=? WHERE id=?",
                                (int(bool(enabled)), "" if enabled else "Disabled", entry_id))
            return True
        except sqlite3.Error as exc:
            self._failed(exc)
            return False
