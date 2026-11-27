//! Windows UI adapter for the restoration's read-only DOS book-display routine.
const std = @import("std");
const book = @import("book.zig");
const pos = @import("position.zig");

const files: book.Files = .{
    .index = blk: {
        var index: [16][]const u8 = undefined;
        for (0..16) |i| index[i] = @embedFile(std.fmt.comptimePrint("book/M80KEY.{X:0>3}", .{i}));
        break :blk index;
    },
    .moves = @embedFile("book/PRBOOK.M80"),
};

export fn book_display(board: *const [120]u8, black: u8, rights: u8, ep: u8, output: *[400]u8) u8 {
    var lost: [4]u16 = undefined;
    for (&lost, 0..) |*value, i| value.* = @intFromBool(rights & (@as(u8, 1) << @intCast(i)) == 0);
    const bp: book.BookPosition = .{ .board = board, .side = if (black != 0) .black else .white, .castle_lost = lost, .ep_square = ep };
    const entry = book.lookup(&files, book.bookKey(bp)) orelse return 0;
    const list = book.readList(&files, entry);
    const display = book.displayList(bp, &list);
    for (display.slice(), 0..) |move, i| {
        output[4*i..][0..4].* = .{ move.from, move.to, move.promotion(), move.grade() };
    }
    return display.len;
}

// Each GUI entry has already passed the chess legality check. Use the port's
// own grade/variety rules, slot weights and DOS random draw for edited lists.
export fn book_pick(board: *const [120]u8, black: u8, ep: u8, entries: [*]const u8,
                    count: u16, mode: u8, seed: *u32) i32 {
    const settings: book.Settings = switch (mode) {
        1 => .standard, 2 => .variety_book, else => .tournament_book,
    };
    const bp: book.BookPosition = .{ .board = board, .side = if (black != 0) .black else .white,
                                     .castle_lost = .{0,0,0,0}, .ep_square = ep };
    var draw: book.Draw = .{};
    for (0..count) |i| {
        const entry = entries[4*i..][0..4];
        const mirror: u8 = if (black != 0) 56 else 0;
        const src = entry[0] ^ mirror;
        const dst = entry[1] ^ mirror;
        if (src > 63 or dst > 63 or entry[2] > 5 or entry[3] > 7) return -1;
        var raw: book.RawList = .{};
        if (entry[2] >= 2 and entry[2] <= 4) {
            const prefix: u16 = entry[2];
            raw.words[0] = prefix | (prefix << 6);
            raw.count = 1;
        }
        raw.words[raw.count] = @as(u16, src) | (@as(u16, dst) << 6) | (@as(u16, entry[3]) << 12);
        raw.grades[raw.count] = entry[3];
        raw.count += 1;
        const part = book.buildDrawFixes(pos.Fixes.corrected, bp, &raw, settings);
        if (part.slots == 0) continue;
        if (part.forced != null) return @intCast(i);
        if (draw.slots + part.slots > book.max_slots) continue;
        for (0..part.slots) |j| {
            draw.slot_move[draw.slots+j] = @intCast(i);
            draw.slot_grade[draw.slots+j] = part.slot_grade[j];
        }
        draw.slots += part.slots;
        draw.total += part.total;
        draw.has_good = draw.has_good or part.has_good;
    }
    var rand: book.Rand = .{ .seed = seed.* };
    const selected = book.choose(&draw, settings, &rand);
    seed.* = rand.seed;
    return if (selected) |index| index else -1;
}
