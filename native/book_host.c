/* Standalone Windows command-line reader for a locally installed Classic book.
   The line protocol is described in BOOK_PROTOCOL.md. No book is compiled in.
   SPDX-License-Identifier: 0BSD (see BOOK_HOST_LICENSE.txt) */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <stdint.h>

#ifndef _WIN64
#error Build for 64-bit Windows.
#endif

typedef uint8_t (*ListMoves)(const uint8_t *, uint8_t, uint8_t, uint8_t, uint8_t *);
typedef int32_t (*PickMove)(const uint8_t *, uint8_t, uint8_t, const uint8_t *,
                            uint16_t, uint8_t, uint32_t *);

typedef struct {
    uint8_t board[120], black, rights, ep;
} Position;

enum { LINE_CAPACITY = 8192, MAX_CANDIDATES = 256 };
static ListMoves list_moves;
static PickMove pick_move;
static HANDLE input, output;
static wchar_t dll_path[32768];
static char line[LINE_CAPACITY];

static int write_text(const char *text) {
    DWORD remaining = (DWORD)lstrlenA(text), written;
    while (remaining) {
        if (!WriteFile(output, text, remaining, &written, NULL) || !written) return 0;
        text += written;
        remaining -= written;
    }
    return 1;
}

/* EOF ends the process when the parent closes its pipe, including a crashed GUI. */
static int read_line(void) {
    static char chunk[4096];
    static DWORD at, end;
    unsigned used = 0;
    int invalid = 0;
    for (;;) {
        if (at == end) {
            if (!ReadFile(input, chunk, sizeof(chunk), &end, NULL) || end == 0) return 0;
            at = 0;
        }
        char c = chunk[at++];
        if (c == '\n') {
            if (used && line[used - 1] == '\r') used--;
            line[used] = 0;
            return invalid ? -1 : 1;
        }
        if (used == sizeof(line) - 1 || !c) invalid = 1;
        else line[used++] = c;
    }
}

/* Splitting preserves empty fields, including a PICK with zero candidates. */
static char *field(char **rest, char delimiter) {
    char *start = *rest;
    if (!start) return NULL;
    char *s = start;
    while (*s && *s != delimiter) s++;
    *rest = *s ? s + 1 : NULL;
    *s = 0;
    return start;
}

static int parse_uint(const char *text, uint32_t *out) {
    if (!text || !*text) return 0;
    uint32_t value = 0;
    for (; *text; text++) {
        unsigned digit = (unsigned)(*text - '0');
        if (digit > 9 || value > (UINT32_MAX - digit) / 10) return 0;
        value = value * 10 + digit;
    }
    *out = value;
    return 1;
}

static char *append_uint(char *out, uint32_t value) {
    char digits[10];
    unsigned n = 0;
    do {
        digits[n++] = (char)('0' + value % 10);
        value /= 10;
    } while (value);
    while (n) *out++ = digits[--n];
    return out;
}

static int square_id(const char *s) {
    if (s[0] < 'a' || s[0] > 'h' || s[1] < '1' || s[1] > '8') return -1;
    return (s[1] - '1') * 8 + s[0] - 'a';
}

static int parse_fen(char *fen, Position *pos) {
    char *ranks = field(&fen, ' ');
    char *side = field(&fen, ' ');
    char *castles = field(&fen, ' ');
    char *ep = field(&fen, ' ');
    if (!ranks || !side || !castles || !ep) return 0;
    if (fen) {
        char *halfmove = field(&fen, ' ');
        char *fullmove = field(&fen, ' ');
        if (!halfmove || !*halfmove || !fullmove || !*fullmove || fen) return 0;
        for (const char *p = halfmove; *p; p++) if (*p < '0' || *p > '9') return 0;
        for (const char *p = fullmove; *p; p++) if (*p < '0' || *p > '9') return 0;
    }
    if (lstrcmpA(side, "b") && lstrcmpA(side, "w")) return 0;
    pos->black = side[0] == 'b';
    for (unsigned i = 0; i < sizeof(pos->board); i++) pos->board[i] = 7;
    const char pieces[] = " PNBRQK pnbrqk";
    int rank = 7, file = 0;
    for (const char *s = ranks; *s; s++) {
        if (*s == '/') {
            if (file != 8 || rank == 0) return 0;
            rank--;
            file = 0;
            continue;
        }
        int count = 1;
        uint8_t piece = 0;
        if (*s >= '1' && *s <= '8') count = *s - '0';
        else {
            for (piece = 1; piece < sizeof(pieces) - 1 && pieces[piece] != *s; piece++) {}
            if (piece == sizeof(pieces) - 1) return 0;
        }
        if (file + count > 8) return 0;
        for (int i = 0; i < count; i++) pos->board[21 + rank * 10 + file++] = piece;
    }
    if (rank != 0 || file != 8) return 0;
    pos->rights = 0;
    if (lstrcmpA(castles, "-")) {
        const char *order = "KQkq";
        if (!*castles) return 0;
        for (; *castles; castles++) {
            unsigned i = 0;
            while (order[i] && order[i] != *castles) i++;
            if (i == 4 || (pos->rights & (1u << i))) return 0;
            pos->rights |= (uint8_t)(1u << i);
        }
    }
    pos->ep = 0;
    if (lstrcmpA(ep, "-")) {
        if (lstrlenA(ep) != 2 || square_id(ep) < 0 || (ep[1] != '6' && ep[1] != '3')) return 0;
        int sq = 21 + (ep[1] - '1') * 10 + ep[0] - 'a';
        int behind = sq + (pos->black ? 10 : -10);
        int pawn = pos->black ? 8 : 1;
        if (ep[1] == (pos->black ? '3' : '6') && !pos->board[sq] &&
            (pos->board[behind - 1] == pawn || pos->board[behind + 1] == pawn))
            pos->ep = (uint8_t)sq;
    }
    return 1;
}

static const char promo[] = "  nbrq";

static int list_response(const Position *pos) {
    uint8_t entries[400];
    unsigned count = list_moves(pos->board, pos->black, pos->rights, pos->ep, entries);
    if (count > sizeof(entries) / 4) return write_text("ERROR invalid provider result\n");
    char response[sizeof("MOVES\n") + 8 * 100] = "MOVES";
    char *p = response + 5;
    for (unsigned i = 0; i < count; i++) {
        uint8_t *entry = entries + 4 * i;
        *p++ = ' ';
        for (unsigned j = 0; j < 2; j++) {
            int file = entry[j] % 10 - 1, rank = entry[j] / 10 - 2;
            if (file < 0 || file > 7 || rank < 0 || rank > 7)
                return write_text("ERROR invalid provider square\n");
            *p++ = (char)('a' + file);
            *p++ = (char)('1' + rank);
        }
        if (entry[2]) {
            if (entry[2] < 2 || entry[2] > 5) return write_text("ERROR invalid provider promotion\n");
            *p++ = promo[entry[2]];
        }
        if (entry[3] > 7) return write_text("ERROR invalid provider grade\n");
        *p++ = ':';
        *p++ = (char)('0' + entry[3]);
    }
    *p++ = '\n';
    *p = 0;
    return write_text(response);
}

static int pick_response(const Position *pos, char *args) {
    char *mode_name = field(&args, '\t');
    char *seed_text = field(&args, '\t');
    uint32_t seed;
    if (!mode_name || !parse_uint(seed_text, &seed) || !args) return write_text("ERROR invalid PICK fields\n");
    uint8_t mode;
    if (!lstrcmpA(mode_name, "Tournament")) mode = 0;
    else if (!lstrcmpA(mode_name, "Standard")) mode = 1;
    else if (!lstrcmpA(mode_name, "Variety")) mode = 2;
    else return write_text("ERROR unknown book mode\n");

    uint8_t entries[4 * MAX_CANDIDATES];
    char *moves[MAX_CANDIDATES];
    unsigned count = 0;
    while (*args) {
        char *move = field(&args, ' ');
        int length = lstrlenA(move);
        if (count == MAX_CANDIDATES || (length != 6 && length != 7) || move[length - 2] != ':' ||
            move[length - 1] < '0' || move[length - 1] > '7' || square_id(move) < 0 || square_id(move + 2) < 0)
            return write_text("ERROR invalid graded move\n");
        uint8_t promotion = 0;
        if (length == 7) {
            for (promotion = 2; promotion <= 5 && promo[promotion] != move[4]; promotion++) {}
            if (promotion > 5) return write_text("ERROR invalid promotion\n");
        }
        uint8_t *entry = entries + 4 * count;
        entry[0] = (uint8_t)square_id(move);
        entry[1] = (uint8_t)square_id(move + 2);
        entry[2] = promotion;
        entry[3] = (uint8_t)(move[length - 1] - '0');
        move[length - 2] = 0;
        moves[count++] = move;
        if (!args) break;
    }
    int32_t index = pick_move(pos->board, pos->black, pos->ep, entries, (uint16_t)count, mode, &seed);
    if (index < -1 || index >= (int32_t)count) return write_text("ERROR invalid provider choice\n");
    char response[40] = "PICKED ";
    char *p = response + 7;
    const char *chosen = index == -1 ? "-" : moves[index];
    while (*chosen) *p++ = *chosen++;
    *p++ = ' ';
    p = append_uint(p, seed);
    *p++ = '\n';
    *p = 0;
    return write_text(response);
}

static int serve(void) {
    if (!write_text("READY 1\n")) return 1;
    for (;;) {
        int status = read_line();
        if (!status) return 0;
        if (status < 0) {
            if (!write_text("ERROR invalid input line\n")) return 1;
            continue;
        }
        if (!lstrcmpA(line, "QUIT")) {
            write_text("BYE\n");
            return 0;
        }
        char *args = line;
        char *command = field(&args, '\t');
        char *fen = field(&args, '\t');
        Position pos;
        int ok;
        if (!fen || !parse_fen(fen, &pos)) ok = write_text("ERROR invalid FEN\n");
        else if (!lstrcmpA(command, "LIST") && !args) ok = list_response(&pos);
        else if (!lstrcmpA(command, "PICK")) ok = pick_response(&pos, args);
        else ok = write_text("ERROR unknown command or extra fields\n");
        if (!ok) return 1;
    }
}

/* Freestanding entry point. The executable imports only Windows system APIs. */
void book_main(void) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    input = GetStdHandle(STD_INPUT_HANDLE);
    output = GetStdHandle(STD_OUTPUT_HANDLE);
    int argc = 0;
    LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv || argc != 2 || !lstrcmpW(argv[1], L"--help")) {
        write_text("Usage: classic-book-host.exe <path-to-book_display.dll>\n"
                   "Reads LIST, PICK and QUIT from stdin. See BOOK_PROTOCOL.md.\n");
        ExitProcess(argv && argc == 2 ? 0 : 2);
    }
    DWORD size = GetFullPathNameW(argv[1], (DWORD)(sizeof(dll_path) / sizeof(*dll_path)), dll_path, NULL);
    LocalFree(argv);
    HMODULE provider = size && size < sizeof(dll_path) / sizeof(*dll_path) ?
        LoadLibraryExW(dll_path, NULL, LOAD_LIBRARY_SEARCH_SYSTEM32) : NULL;
    if (!provider) {
        write_text("ERROR cannot open the local book DLL\n");
        ExitProcess(3);
    }
    list_moves = (ListMoves)(void *)GetProcAddress(provider, "book_display");
    pick_move = (PickMove)(void *)GetProcAddress(provider, "book_pick");
    if (!list_moves || !pick_move) {
        write_text("ERROR missing required local book functions\n");
        ExitProcess(4);
    }
    int result = serve();
    FreeLibrary(provider);
    ExitProcess((UINT)result);
}
