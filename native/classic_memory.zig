//! Classic's process-private cache. The UCI worker alone writes between searches.
//! Search workers read immutable entries; clocks, verification and counts are worker-local.
const std = @import("std");
const fen = @import("fen.zig");
const pos = @import("position.zig");
const legal = @import("legality.zig");
const mg = @import("movegen.zig");

pub const Entry = struct {
    move: fen.UciMove,
    depth: u8,
    cp: i16,
};

// Two 65,536-position libraries. Empty tables cost no heap memory. The map
// grows geometrically up to 262,144 buckets with at most 75% occupancy.
const max_entries = 2 * 65_536;
const allocator = std.heap.page_allocator;
const Key = struct {
    board_hash: u48,
    desc: fen.Description,
};

fn hashContext(board_hash: u48, side: pos.Side, clock: u16) u64 {
    const context = (@as(u64, clock) << 48) ^ (@as(u64, @backingInt(side)) * 0x9E3779B97F4A7C15);
    return std.hash.int(@as(u64, board_hash) ^ context);
}

const KeyContext = struct {
    pub fn hash(_: @This(), key: Key) u64 {
        return hashContext(key.board_hash, key.desc.side_to_move, key.desc.halfmove_clock);
    }
    pub fn eql(_: @This(), a: Key, b: Key) bool {
        return a.board_hash == b.board_hash and a.desc.side_to_move == b.desc.side_to_move and
            a.desc.halfmove_clock == b.desc.halfmove_clock and a.desc.en_passant == b.desc.en_passant and
            std.meta.eql(a.desc.castling, b.desc.castling) and boardEqual(&a.desc.board, &b.desc.board);
    }
};
const Table = std.HashMapUnmanaged(Key, Entry, KeyContext, 75);
var entries: Table = .empty;
var removals_since_rehash: usize = 0;

pub fn count() usize {
    return entries.count();
}

pub fn clear() void {
    entries.deinit(allocator);
    entries = .empty;
    removals_since_rehash = 0;
}

// Search borrows the existing board. Only a matching fingerprint reaches the
// exact comparison, where we also normalize a potentially pinned en passant pawn.
const SearchKey = struct {
    board_hash: u48,
    p: *const pos.Position,
    side: pos.Side,
    clock: u16,
    raw_ep: u8,
};
const SearchContext = struct {
    pub fn hash(_: @This(), q: SearchKey) u64 {
        return hashContext(q.board_hash, q.side, q.clock);
    }
    pub fn eql(_: @This(), q: SearchKey, key: Key) bool {
        const d = &key.desc;
        return q.board_hash == key.board_hash and q.side == d.side_to_move and q.clock == d.halfmove_clock and
            std.meta.eql(rights(q.p), d.castling) and boardEqual(&q.p.board, &d.board) and
            effectiveEp(&q.p.board, q.side, q.raw_ep) == d.en_passant;
    }
};

fn rights(p: *const pos.Position) fen.Castling {
    return .{ .white_short = p.oo_lost_at[0] == 0, .white_long = p.ooo_lost_at[0] == 0,
        .black_short = p.oo_lost_at[1] == 0, .black_long = p.ooo_lost_at[1] == 0 };
}

fn boardEqual(a: *const [120]u8, b: *const [120]u8) bool {
    for (0..8) |rank| {
        const sq = 21 + 10 * rank;
        if (!std.mem.eql(u8, a[sq..][0..8], b[sq..][0..8])) return false;
    }
    return true;
}

fn effectiveEp(b: *const [120]u8, side: pos.Side, target: u8) ?u8 {
    if (target == 0) return null;
    const white = side == .white;
    if (!fen.onBoard(target) or fen.rankOf(target) != @as(u8, if (white) 5 else 2) or
        b[target] != pos.empty) return null;
    const pawn: u8 = if (white) pos.white_pawn else pos.black_pawn;
    const victim = if (white) target - 10 else target + 10;
    if (b[victim] != (if (white) pos.black_pawn else pos.white_pawn)) return null;
    if (b[victim - 1] != pawn and b[victim + 1] != pawn) return null;
    const king_code: u8 = if (white) pos.white_king else pos.black_king;
    const king = for (21..99) |i| {
        if (b[i] == king_code) break @as(u8, @intCast(i));
    } else return null;
    for ([_]u8{victim - 1, victim + 1}) |from| {
        if (b[from] != pawn) continue;
        var after = b.*;
        after[from] = pos.empty;
        after[victim] = pos.empty;
        after[target] = pawn;
        if (!fen.attackedBy(&after, king, !white)) return target;
    }
    return null;
}

fn parseKey(text: []const u8) ?Key {
    var it = std.mem.tokenizeAny(u8, text, " \t");
    for (0..6) |_| _ = it.next() orelse return null;
    if (it.next() != null) return null;
    var desc = fen.parse(text) catch return null;
    fen.checkConsistency(&desc) catch return null;
    desc.en_passant = effectiveEp(&desc.board, desc.side_to_move, desc.en_passant orelse 0);
    const p: pos.Position = .{ .board = desc.board,
        .oo_lost_at = .{ @intFromBool(!desc.castling.white_short), @intFromBool(!desc.castling.black_short) },
        .ooo_lost_at = .{ @intFromBool(!desc.castling.white_long), @intFromBool(!desc.castling.black_long) } };
    return .{ .board_hash = p.hashFromScratch().main, .desc = desc };
}

const Record = struct { key: Key, entry: Entry };

fn parseRecord(row: []const u8) ?Record {
    var it = std.mem.tokenizeAny(u8, row, " \t");
    const depth = std.fmt.parseInt(u8, it.next() orelse return null, 10) catch return null;
    const cp = std.fmt.parseInt(i16, it.next() orelse return null, 10) catch return null;
    const move = fen.parseMove(it.next() orelse return null) catch return null;
    if (depth < 4 or depth > 35 or cp < -9850 or cp > 9850) return null;
    return .{ .key = parseKey(it.rest()) orelse return null, .entry = .{ .move = move, .depth = depth, .cp = cp } };
}

fn add(table: *Table, row: []const u8, unique: bool) bool {
    const record = parseRecord(row) orelse return false;
    if (table.getPtr(record.key)) |previous| {
        if (unique) return false;
        if (record.entry.depth >= previous.depth) previous.* = record.entry;
        return true;
    }
    if (table.count() == max_entries) return false;
    table.putNoClobber(allocator, record.key, record.entry) catch return false;
    return true;
}

fn load(expected: u32, reader: *std.Io.Reader) bool {
    // Decode the snapshot off to the side. A truncated file, bad record,
    // duplicate position or allocation failure leaves the current table intact.
    var next: Table = .empty;
    defer next.deinit(allocator);
    if (expected != 0) next.ensureTotalCapacity(allocator, expected) catch return false;
    while (reader.takeDelimiter('\n') catch return false) |line| {
        if (next.count() == expected or !add(&next, std.mem.trimEnd(u8, line, "\r"), true)) return false;
    }
    if (next.count() != expected) return false;
    std.mem.swap(Table, &entries, &next);
    removals_since_rehash = 0;
    return true;
}

fn patch(expected: u32, operations: u32, reader: *std.Io.Reader) bool {
    var changes: std.HashMapUnmanaged(Key, ?Entry, KeyContext, 75) = .empty;
    defer changes.deinit(allocator);
    var final_count = entries.count();
    while (reader.takeDelimiter('\n') catch return false) |line| {
        if (changes.count() == operations) return false;
        var it = std.mem.tokenizeAny(u8, std.mem.trimEnd(u8, line, "\r"), " \t");
        const op = it.next() orelse return false;
        var key: Key = undefined;
        var value: ?Entry = null;
        if (std.mem.eql(u8, op, "add")) {
            const record = parseRecord(it.rest()) orelse return false;
            key = record.key;
            value = record.entry;
        } else if (std.mem.eql(u8, op, "remove")) {
            key = parseKey(it.rest()) orelse return false;
        } else return false;
        const change = changes.getOrPut(allocator, key) catch return false;
        if (change.found_existing) return false;
        change.value_ptr.* = value;
        const exists = entries.contains(key);
        if (value == null) {
            if (!exists) return false;
            final_count -= 1;
        } else if (!exists) final_count += 1;
    }
    if (changes.count() != operations or final_count != expected) return false;
    // Reserve all space before any change becomes visible. Removals go first
    // so even a full table can exchange old records for an equal number of new ones.
    entries.ensureTotalCapacity(allocator, final_count) catch return false;
    var it = changes.iterator();
    while (it.next()) |change| {
        if (change.value_ptr.* == null) {
            const removed = entries.remove(change.key_ptr.*);
            std.debug.assert(removed);
            removals_since_rehash += 1;
        }
    }
    it = changes.iterator();
    while (it.next()) |change| {
        if (change.value_ptr.*) |entry| entries.putAssumeCapacity(change.key_ptr.*, entry);
    }
    if (final_count == 0) {
        clear();
    } else if (removals_since_rehash >= entries.capacity() / 8) {
        entries.rehash(KeyContext{});
        removals_since_rehash = 0;
    }
    return true;
}

pub fn command(value: []const u8, io: std.Io) enum { ok, loaded, invalid } {
    if (std.mem.eql(u8, value, "clear") or std.mem.eql(u8, value, "empty")) {
        clear();
        return .ok;
    }
    var it = std.mem.tokenizeAny(u8, value, " \t");
    const verb = it.next() orelse return .invalid;
    const full = std.mem.eql(u8, verb, "load");
    if (full or std.mem.eql(u8, verb, "patch")) {
        const expected = std.fmt.parseInt(u32, it.next() orelse return .invalid, 10) catch return .invalid;
        const operations = if (full) 0 else
            std.fmt.parseInt(u32, it.next() orelse return .invalid, 10) catch return .invalid;
        const path = std.mem.trim(u8, it.rest(), " \t");
        if (expected > max_entries or operations > 2048 or !std.fs.path.isAbsolute(path)) return .invalid;
        const file = std.Io.Dir.openFileAbsolute(io, path, .{}) catch return .invalid;
        defer file.close(io);
        var buffer: [16 * 1024]u8 = undefined;
        var reader = file.reader(io, &buffer);
        const ok = if (full) load(expected, &reader.interface) else patch(expected, operations, &reader.interface);
        return if (ok) .loaded else .invalid;
    }
    return if (std.mem.eql(u8, verb, "add") and add(&entries, it.rest(), false)) .ok else .invalid;
}

pub const Stats = struct {
    root_hits: u32 = 0,
    root_reorders: u32 = 0,
    interior_hits: u32 = 0,
    interior_reorders: u32 = 0,
    verifications: u32 = 0,
    pub fn add(s: *Stats, other: Stats) void {
        s.root_hits += other.root_hits;
        s.root_reorders += other.root_reorders;
        s.interior_hits += other.interior_hits;
        s.interior_reorders += other.interior_reorders;
        s.verifications += other.verifications;
    }
};

// The original's setup mode resets the fifty-move count. Derive the actual clock
// from the UCI position command independently, including games beginning from FEN.
pub fn rootClock(start: *const fen.Description, moves: []const fen.UciMove) u16 {
    var b = start.board;
    var c = start.halfmove_clock;
    for (moves) |m| {
        const pc = b[m.from];
        const pawn = pc == pos.white_pawn or pc == pos.black_pawn;
        c = if (pawn or b[m.to] != 0) 0 else c +| 1;
        if (pawn and b[m.to] == 0 and m.from % 10 != m.to % 10)
            b[if (pc == pos.white_pawn) m.to - 10 else m.to + 10] = 0;
        if (pc == pos.white_king or pc == pos.black_king) {
            if (m.to == m.from + 2) {
                b[m.from + 1] = b[m.to + 1];
                b[m.to + 1] = 0;
            } else if (m.from == m.to + 2) {
                b[m.from - 1] = b[m.to - 2];
                b[m.to - 2] = 0;
            }
        }
        b[m.from] = 0;
        b[m.to] = if (m.promotion == 0) pc else m.promotion + @as(u8, if (pc == pos.black_pawn) 7 else 0);
    }
    return c;
}

pub const Search = struct {
    active: bool = false,
    checking: bool = false,
    key_delta: u48 = 0,
    clock: [pos.max_ply]?u16 = @splat(null),
    stats: Stats = .{},

    pub fn made(s: *Search, p: *const pos.Position, m: pos.Move, ply: usize) void {
        if (!s.active or ply < 2 or ply >= s.clock.len) return;
        const parent = s.clock[ply - 1] orelse { s.clock[ply] = null; return; };
        const pc = p.board[m.from];
        s.clock[ply] = if (pc == pos.white_pawn or pc == pos.black_pawn or p.board[m.to] != 0)
            0 else parent +| 1;
    }

    pub fn find(s: *const Search, p: *const pos.Position, side: pos.Side, ply: usize) ?*const Entry {
        if (!s.active or ply > 12) return null;
        const clock = s.clock[ply] orelse return null;
        if (clock >= 80) return null;
        const query: SearchKey = .{ .board_hash = p.hash_key ^ s.key_delta, .p = p,
            .side = side, .clock = clock, .raw_ep = p.ep_square_by_ply[ply] };
        return entries.getPtrAdapted(query, SearchContext{});
    }
};

pub fn moveIndex(e: *const Entry, moves: []const pos.Move, p: *const pos.Position, side: pos.Side, ply: usize) ?usize {
    for (moves, 0..) |m, i| {
        if (m.from != e.move.from or m.to != e.move.to) continue;
        const promotion = if (m.flag >= 2 and m.flag <= 5) m.flag else 0;
        if (promotion != e.move.promotion) continue;
        var copy = p.*;
        if (legal.makeIfKingSafe(&copy, m, side, ply + 1) == null) return i;
    }
    return null;
}

pub fn validReply(e: *const Entry, d: anytype, side: pos.Side, ply: usize) bool {
    var p = d.p;
    var sc = d.s;
    var sv = d.sv;
    var moves: mg.MoveList = undefined;
    const n = legal.generate(.corrected, &p, &sc, &sv, &moves, side, ply);
    return n <= moves.len and moveIndex(e, moves[0..n], &d.p, side, ply) != null;
}

pub fn disagrees(e: *const Entry, result: i16, alpha: i16, beta: i16) bool {
    if (result == 0 or result < -19000 or result > 19000) return false;
    const remembered: i32 = @as(i32, e.cp) * 2;
    // Fail-low is an upper bound. Fail-high is a lower bound. Only evidence
    // pointing AWAY from the remembered score can justify another search.
    return (result < beta and remembered - result >= 60) or
        (result > alpha and result - remembered >= 60);
}
