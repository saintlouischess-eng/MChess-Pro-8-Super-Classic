"""Create a private Classic graphics directory from the user's own local material."""
import argparse
import hashlib
import importlib.util
from itertools import groupby
import json
import marshal
import os
from pathlib import Path
import sys
import tempfile
import types
import zlib

import chess
from PIL import Image, ImageChops, ImageDraw


LIGHT = (194, 242, 242)
DARK = (0, 129, 178)
SCREEN_SIZE = (640, 480)
FILES = {"pieces.png", "glyphs.json", "menubar.png", "title.png", "graphics.json", "classic.ico"}
PIXEL_DIGESTS = {
    "pieces.png": "744bc9ec9f161bbc1c568289e6f9729a404b243e082de6ab48cee7e5301de3f4",
    "menubar.png": "f838ce8b50fe47bda03e1907beb8530755cbba601179ded3aa8acb059aad672b",
    "title.png": "312d91afcfcc83e791594446b2d203e6dae5f0def991858211e5302c818990e1",
}
GLYPH_DIGEST = "d650aa8e7a51991d4dff1fdbe1a6d6a6b49ca52fa1e632a99b8cc9cfb8d457c6"
ICON_DIGESTS = {
    16: "4bcdde8524581b810176feb4548f5f8180368077bab991a1269b75d64b257d12",
    32: "0cbff0ccdeedf6aa9b0086f4689f7cabf65bf3eeef8483ec42aa0f28ec7e30ba",
    48: "d95db7f2deeac11d725672cb5211626428af571ed0cf631c1feea742d4f4949c",
    64: "ac2cb205a75f186e50ce183621460aab85824c77c71554f186f68bc291a9bedd",
}
REFERENCE_PIXELS = "eef726c39966a3d383c433ce9daea4ecab5e333107885059664bedfb67012dac"
LEGACY_SHA256 = "ea599cd0f9cf61e3404bacb2590ab1628cea03d281f2a1aed8993f8917f336f1"
# Absolute locations and compressed sizes in that one exact Windows executable.
# Reading only its graphics streams keeps the importer independent of PyInstaller.
LEGACY_STREAMS = {
    "glyphs.json": (286720 + 12944641, 329),
    "menubar.png": (286720 + 12944970, 743),
    "pieces.png": (286720 + 12945713, 6072),
    "screen": (44929111 + 2623809, 12265),
}
ALTERNATE_SQUARES = {
    (chess.Piece(chess.KING, chess.WHITE), False): chess.D1,
    (chess.Piece(chess.QUEEN, chess.WHITE), True): chess.E1,
    (chess.Piece(chess.KING, chess.BLACK), True): chess.D8,
    (chess.Piece(chess.QUEEN, chess.BLACK), False): chess.E8,
}


def read_image(path, size, mode):
    with Image.open(path) as image:
        if image.format != "PNG" or image.size != size:
            raise ValueError(f"{path}: expected a {size[0]}x{size[1]} PNG.")
        return image.convert(mode)


def square_image(image, square):
    x = 22 + 47 * chess.square_file(square)
    y = 25 + 47 * (7 - chess.square_rank(square))
    return image.crop((x, y, x + 47, y + 47))


def sprite_from_tile(tile, piece, dark, *, clear_background=False):
    background = DARK if dark else LIGHT
    ink = (226, 178, 16) if piece.color else (194, 194, 145)
    palette = set(tile.getdata())
    if palette != {background, ink, (0, 0, 0)}:
        raise ValueError(f"Unexpected pixels for {piece.symbol()}. Use an unscaled, lossless DOS capture with default colors and no selection or pointer over the board.")
    pixels = [(*pixel, 255) if pixel != background else
              (0, 0, 0, 0) if clear_background else (*pixel, 0)
              for pixel in tile.getdata()]
    sprite = Image.new("RGBA", tile.size)
    sprite.putdata(pixels)
    return sprite


def capture_glyphs(reference, known_reference):
    # These menu labels are stable for English MCP8. The bottom status labels
    # vary in a user's own captures, so sample them only on the identified image.
    labels = [(x, 0, name, (0, 0, 170)) for x, name in zip(
        (16, 88, 136, 200, 272, 352, 432, 480),
        ("Actions", "File", "Levels", "Display", "Settings", "Openings", "Book", "Analysis"))]
    if known_reference:
        labels.extend((
            (8, 432, "DEPTH", (242, 242, 242)),
            (88, 432, "Considering", (242, 242, 242)),
            (320, 432, "Planning", (242, 242, 242)),
            (480, 448, "Positions", (242, 242, 242)),
            (8, 463, "A00 Grob's attack.", (0, 226, 0))))
    glyphs = {}
    for x, y, label, color in labels:
        for i, char in enumerate(label):
            if char == " " or char in glyphs:
                continue
            left = x + i * 8
            cell = reference.crop((left, y, left + 8, y + 16))
            mask = Image.new("1", (8, 16))
            mask.putdata([pixel == color for pixel in cell.getdata()])
            if mask.getbbox():
                glyphs[char] = mask.tobytes().hex()
    return glyphs


def capture_graphics(folder, capture, variants, alternate_board):
    reference = read_image(capture, SCREEN_SIZE, "RGB")
    reference_hash = hashlib.sha256(reference.tobytes()).hexdigest()
    board = chess.Board()
    for san in ("g4", "d5", "a3", "Bxg4"):
        board.push_san(san)
    sprites = {}
    for square in chess.SQUARES:
        piece = board.piece_at(square)
        dark = (chess.square_file(square) + chess.square_rank(square)) % 2 == 0
        tile = square_image(reference, square)
        if piece and (piece, dark) not in sprites:
            sprites[piece, dark] = sprite_from_tile(tile, piece, dark)
        expected = Image.new("RGB", (47, 47), DARK if dark else LIGHT)
        if piece:
            sprite = sprites[piece, dark]
            expected.paste(sprite, (0, 0), sprite)
        if ImageChops.difference(expected, tile).getbbox():
            raise ValueError(f"Board mismatch on {chess.square_name(square)}. Expected the position after 1.g4 d5 2.a3 Bxg4 with White below.")
    alternate = read_image(alternate_board, SCREEN_SIZE, "RGB") if alternate_board else None
    for (piece, dark), square in ALTERNATE_SQUARES.items():
        if variants:
            name = "-".join(("white" if piece.color else "black", chess.piece_name(piece.piece_type), "dark" if dark else "light")) + ".png"
            sprite = read_image(Path(variants) / name, (47, 47), "RGBA")
            if set(sprite.getchannel("A").getdata()) != {0, 255}:
                raise ValueError(f"{name} requires a transparent background and opaque piece.")
            clean = Image.new("RGBA", sprite.size)
            clean.paste(sprite, (0, 0), sprite)
            sprite = clean
        elif alternate is not None:
            sprite = sprite_from_tile(square_image(alternate, square), piece, dark, clear_background=True)
        else:
            raise ValueError("The Classic board needs the alternate-square board capture or four king/queen tiles.")
        # The alternate shade changes the interior ink and a few edge pixels.
        # Compare with the same piece from the main board to catch swapped K/Q.
        silhouette = sprite.getchannel("A")
        original = sprites[piece, not dark].getchannel("A")
        difference = ImageChops.difference(silhouette, original).histogram()[255]
        if difference > 0.02 * original.histogram()[255]:
            raise ValueError(f"Alternate silhouette does not match the {chess.piece_name(piece.piece_type)} expected on {chess.square_name(square)}.")
        sprites[piece, dark] = sprite
    atlas = Image.new("RGBA", (282, 188))
    for (piece, dark), sprite in sprites.items():
        row = (0 if piece.color else 2) + int(dark)
        atlas.paste(sprite, ((piece.piece_type - 1) * 47, row * 47))
    atlas.save(folder / "pieces.png")
    reference.crop((0, 0, 640, 16)).save(folder / "menubar.png")
    glyphs = capture_glyphs(reference, reference_hash == REFERENCE_PIXELS)
    (folder / "glyphs.json").write_text(json.dumps(glyphs), encoding="ascii")
    return {"board": "user capture", "capture_rgb_sha256": reference_hash,
            "alternate_squares": "four supplied tiles" if variants else
            "second board capture"}


def legacy_title(module_bytes, glyph_file):
    """Read graphic literals from the verified build. No imported bytecode is run."""
    from screen import BitmapText

    code = marshal.loads(module_bytes)
    for name in ("Screen", "splash"):
        code = next(value for value in code.co_consts
                    if isinstance(value, types.CodeType) and value.co_name == name)
    # These indices describe the constants layout in that build's splash routine.
    # The outlines, letterforms, lines of text, palette and layout come from it.
    data = code.co_consts
    text = BitmapText(glyph_file)
    text.image = Image.new(data[1], data[2], data[3])
    draw = ImageDraw.Draw(text.image)
    draw.rectangle(data[4], outline=data[5], width=data[6])
    rows = [data[8:10], *data[10:13], data[13:15]]
    block = data[16]
    for row, spans in enumerate(rows):
        y = data[15] + row * block
        for left, right in spans:
            draw.rectangle((left, y, right - 1, y + block - 1), fill=data[19])
    masks = dict(zip(data[25], data[21:25]))
    for letter, left in zip(data[26], data[27]):
        for row, bits in enumerate(masks[letter]):
            for col, bit in enumerate(bits):
                if bit == data[28]:
                    x, y = left + block * col, data[29] + block * row
                    draw.rectangle((x, y, x + block - 1, y + block - 1), fill=data[31])
    text.text(data[32], data[33], data[34], data[35])
    text.text(data[36], data[33], data[37], data[35])
    text.text(block, data[38], data[39])
    text.text(block, data[40], data[41])
    text.text(data[42], data[43], data[44], data[35])
    for y, line in data[45]:
        x = (text.image.width - 8 * len(line)) // 2
        text.text(x, y, line, data[48])
        draw.line((x, y + block - 1, x + len(line) * 8 - 1, y + block - 1), fill=data[48])
    draw.rectangle(data[49], fill=data[50])
    text.text(block, data[51], data[52])
    return text.image


def extract_legacy(folder, path, recover_title):
    with Path(path).open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != LEGACY_SHA256:
            raise ValueError("Unrecognized Classic executable. Use the verified private 1.0 GUI executable, or supply the local board and title captures.")
        def stream(name):
            offset, size = LEGACY_STREAMS[name]
            source.seek(offset)
            return zlib.decompress(source.read(size))

        for name in ("glyphs.json", "menubar.png", "pieces.png"):
            (folder / name).write_bytes(stream(name))
        if recover_title and sys.implementation.name == "cpython" and importlib.util.MAGIC_NUMBER == bytes.fromhex("cb0d0d0a"):
            return legacy_title(stream("screen"), folder / "glyphs.json")
    return None


def make_window_icon(folder):
    with Image.open(folder / "pieces.png") as pieces:
        knight = pieces.crop((47, 0, 94, 47)).resize((60, 60), Image.Resampling.NEAREST)
    icon = Image.new("RGBA", (64, 64), (16, 32, 97, 255))
    icon.alpha_composite(knight, (2, 2))
    icon.save(folder / "classic.ico", sizes=[(size, size) for size in ICON_DIGESTS])


def title_from_capture(path, glyph_file):
    """Read the two emblems from the user's DOS title and typeset the Classic credits."""
    from screen import BitmapText

    with Image.open(path) as source:
        if source.format != "PNG" or not (160 <= source.width <= 4096 and 118 <= source.height <= 3072):
            raise ValueError("Choose a PNG of the complete DOS title screen or the Classic startup screen.")
        image = source.convert("RGB")
    if image.size == SCREEN_SIZE and hashlib.sha256(image.tobytes()).hexdigest() == PIXEL_DIGESTS["title.png"]:
        return image, "user Classic title capture"
    image.thumbnail((800, 600))
    text = BitmapText(glyph_file)
    text.image = Image.new("RGB", SCREEN_SIZE, "black")
    draw = ImageDraw.Draw(text.image)
    draw.rectangle((0, 8, 639, 479), outline="white", width=8)
    # The two bands consist of five rows of large cells. Read the filled cells
    # from color centers, which survive palette variation and screenshot scaling.
    for upper in (True, False):
        scan_top, scan_bottom = (0, .245) if upper else (.245, .46)
        ink = set()
        for y in range(int(image.height * scan_top), int(image.height * scan_bottom)):
            for x in range(image.width):
                red, green, blue = image.getpixel((x, y))
                colored = min(green, blue) > 128 and min(green, blue) - red > 60 if upper else (
                    red > 128 and red - max(green, blue) > 60)
                if colored:
                    ink.add((x, y))
        if not ink:
            raise ValueError("No matching colored emblem found. Choose the full MChess Professional 8 title screen.")
        columns = sorted({x for x, y in ink})
        if upper:
            spans = [(columns[0], columns[-1] + 1)]
            placements = [(272, 12)]
            top, width, color = 32, 8, "#44e7f6"
        else:
            spans = []
            for _, run in groupby(enumerate(columns), key=lambda item: item[1] - item[0]):
                group = [x for index, x in run]
                spans.append((group[0], group[-1] + 1))
            placements = [(72, 4), (168, 6), (288, 4), (384, 4), (480, 4)]
            top, width, color = 128, 16, "#ff6453"
        if len(spans) != len(placements):
            raise ValueError("The title letter spacing does not match. Choose a complete unobstructed DOS title screenshot.")
        first = min(y for x, y in ink)
        height = max(y for x, y in ink) - first + 1
        for (left, right), (origin, count) in zip(spans, placements):
            for row in range(5):
                sample_y = int(first + (row + .5) * height / 5)
                for col in range(count):
                    sample_x = int(left + (col + .5) * (right - left) / count)
                    if (sample_x, sample_y) in ink:
                        x, y = origin + col * width, top + 16 * row
                        draw.rectangle((x, y, x + width - 1, y + 15), fill=color)
    for x, y, words, color in (
        (272, 223, "PROFESSIONAL", "#6060ff"), (512, 223, "VERSION 8.0", "#6060ff"),
        (16, 255, "by Marty Hirsch -- (C) Copyright 1992-99 -- all rights reserved worldwide", "#f2f2f2"),
        (16, 271, "Opening book by Sandro Necchi -- (C) Copyright 1992-99", "#f2f2f2"),
        (232, 303, "Update of the 1995 ...", "#6060ff"),
    ):
        text.text(x, y, words, color)
    for y, words in ((335, "ABSOLUTE WORLD MICROCOMPUTER CHESS CHAMPION"),
                     (367, "WORLD MICROCOMPUTER PROFESSIONAL CHESS CHAMPION")):
        x = (640 - len(words) * 8) // 2
        text.text(x, y, words, "#42e7f0")
        draw.line((x, y + 15, x + len(words) * 8 - 1, y + 15), fill="#42e7f0")
    draw.rectangle((16, 448, 247, 463), fill="#000085")
    text.text(16, 447, "Press any key to continue.  _")
    # verify_visuals checks every output pixel after the icon is generated.
    return text.image, "emblems recovered from user DOS title capture"


def verify_visuals(folder):
    for name, size, mode in (("pieces.png", (282, 188), "RGBA"),
                             ("menubar.png", (640, 16), "RGB"), ("title.png", SCREEN_SIZE, "RGB")):
        image = read_image(folder / name, size, mode)
        if hashlib.sha256(image.tobytes()).hexdigest() != PIXEL_DIGESTS[name]:
            raise ValueError(f"{name} differs from the verified Classic pixels. Supply the matching Classic reference.")
    glyphs = json.loads((folder / "glyphs.json").read_text(encoding="ascii"))
    canonical = json.dumps(glyphs, sort_keys=True, separators=(",", ":")).encode("ascii")
    if hashlib.sha256(canonical).hexdigest() != GLYPH_DIGEST:
        raise ValueError("The glyph masks differ from the verified Classic board capture.")
    with Image.open(folder / "classic.ico") as icon:
        if icon.format != "ICO" or icon.ico.sizes() != {(s, s) for s in ICON_DIGESTS}:
            raise ValueError("The private Classic window icon is incomplete.")
        for size, digest in ICON_DIGESTS.items():
            if hashlib.sha256(icon.ico.getimage((size, size)).convert("RGBA").tobytes()).hexdigest() != digest:
                raise ValueError("The private window icon differs from the verified Classic icon.")


def provision_graphics(output, *, capture=None, variants=None, alternate_board=None, classic_exe=None, title=None):
    """Build a dedicated graphics directory. Existing unrelated files are protected."""
    if bool(capture) == bool(classic_exe):
        raise ValueError("Choose one board source: a local board capture or the private Classic GUI executable.")
    if (variants and alternate_board) or (classic_exe and (variants or alternate_board)):
        raise ValueError("Choose one optional source for alternate pieces when importing a board capture.")
    if capture and (not title or not (variants or alternate_board)):
        raise ValueError("Supply a full DOS title or matching Classic title PNG and either the four alternate-square tiles or a second board capture.")
    output = Path(output).absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.is_symlink() or getattr(os.path, "isjunction", lambda path: False)(output) or (output.exists() and
            (not output.is_dir() or any(p.name not in FILES or not p.is_file() or p.is_symlink() for p in output.iterdir()))):
        raise ValueError(f"{output} must be a dedicated graphics directory.")
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".classic-graphics-") as tmp:
        work = Path(tmp) / "new"
        work.mkdir()
        splash = None
        if classic_exe:
            splash = extract_legacy(work, classic_exe, not title)
            info = {"board": "verified private Classic executable", "alternate_squares": "four original Classic variants"}
        else:
            info = capture_graphics(work, capture, variants, alternate_board)
        if title:
            splash, info["title"] = title_from_capture(title, work / "glyphs.json")
        elif splash is not None:
            info["title"] = "verified private Classic executable"
        else:
            raise ValueError("Supply the matching Classic title PNG, or use the packaged Windows app to recover it from your private Classic EXE.")
        splash.save(work / "title.png")
        make_window_icon(work)
        verify_visuals(work)
        (work / "graphics.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
        previous = Path(tmp) / "previous"
        if output.exists():
            output.rename(previous)
        try:
            work.rename(output)
        except OSError:
            if previous.exists() and not output.exists():
                previous.rename(output)
            raise
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    board = parser.add_mutually_exclusive_group(required=True)
    board.add_argument("--classic-exe", type=Path, help="existing private 1.0 Classic GUI EXE")
    board.add_argument("--capture", type=Path, help="English DOS board after 1.g4 d5 2.a3 Bxg4, White below, default colors, 640x480 PNG")
    alternate = parser.add_mutually_exclusive_group()
    alternate.add_argument("--variants", type=Path, help="directory with the four transparent 47x47 king/queen PNGs")
    alternate.add_argument("--alternate-board", type=Path, help="640x480 DOS board with white Kd1 Qe1, black Kd8 Qe8")
    parser.add_argument("--title", type=Path, help="complete authorized DOS title screenshot or matching Classic startup PNG")
    parser.add_argument("--output", type=Path, help="dedicated graphics directory (defaults to the local component pack)")
    args = vars(parser.parse_args())
    if args["output"] is None:
        from runtime_components import component_dir
        args["output"] = component_dir() / "graphics"
    try:
        info = provision_graphics(**args)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Graphics setup: {error}\n")
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
