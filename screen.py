"""640 by 480 indexed-style screen, scaled only after all VGA pixels are drawn."""
from functools import lru_cache
import json
import os
from pathlib import Path
import struct

import chess
from PIL import Image, ImageDraw, ImageFont

ASSETS = Path(__file__).resolve().parent / "assets"
NAVY, GREEN, INK = "#102061", "#00e200", "#f2f2f2"
EDGE, SILVER, BLUE = "#e29100", "#d2d2d2", "#0000aa"
DEFAULT_COLORS = ("#c2f2f2", "#0081b2")
MENU_NAMES = ("Actions", "File", "Levels", "Display", "Settings", "Openings", "Book", "Analysis")
MENU_X = (16, 88, 136, 200, 272, 352, 432, 480)
SPRITE = 47


def oem_font():
    """Read the installed Windows VGA OEM 8x12 raster font (NE/FNT v2)."""
    fonts = {}
    path = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts/vgaoem.fon"
    try:
        data = path.read_bytes()
        ne = struct.unpack_from("<I", data, 60)[0]
        resource = ne + struct.unpack_from("<H", data, ne + 36)[0]
        shift = struct.unpack_from("<H", data, resource)[0]
        ptr = resource + 2
        while (kind := struct.unpack_from("<H", data, ptr)[0]):
            count = struct.unpack_from("<H", data, ptr + 2)[0]
            ptr += 8
            for _ in range(count):
                offset, length = struct.unpack_from("<HH", data, ptr)
                ptr += 12
                if kind != 0x8008:
                    continue
                blob = data[offset << shift:][:length << shift]
                if struct.unpack_from("<H", blob, 0)[0] != 0x200:
                    continue
                height = struct.unpack_from("<H", blob, 88)[0]
                first, last = blob[95:97]
                for code in range(first, last+1):
                    width, start = struct.unpack_from("<HH", blob, 118 + 4*(code-first))
                    if width == 8:
                        img = Image.frombytes("1", (8,height), blob[start:start+height])
                        cell = Image.new("1", (8,16))
                        cell.paste(img, (0,(16-height)//2))
                        fonts[bytes([code]).decode("cp437")] = cell
                return fonts
    except (OSError, IndexError, struct.error, ValueError):
        pass
    return fonts


class BitmapText:
    def __init__(self, glyph_file):
        self.glyphs = oem_font()
        for char, mask in json.loads(Path(glyph_file).read_text(encoding="ascii")).items():
            self.glyphs[char] = Image.frombytes("1", (8,16), bytes.fromhex(mask))
        self.fallback = ImageFont.load_default()

    @lru_cache(maxsize=512)
    def glyph(self, c):
        if c in self.glyphs:
            return self.glyphs[c]
        mask = Image.new("1",(8,16))
        ImageDraw.Draw(mask).text((0,1), c, font=self.fallback, fill=1)
        return mask

    def text(self, x, y, value, color=INK, width=None):
        for i, c in enumerate(str(value)[:width]):
            if c != " ":
                self.image.paste(color, (x+8*i,y,x+8*i+8,y+16), self.glyph(c))



class Screen(BitmapText):
    arrows=(("forward",432,166),("up",432,249),("down",432,313),("back",432,395))
    book_capacity=15
    book_first_y=176
    book_left={chess.WHITE:472,chess.BLACK:560}
    book_right={chess.WHITE:536,chess.BLACK:624}

    def footer_row(self, y, label, value):
        """The DOS right panel occupies columns 60 through 78, inclusive."""
        left, right = 480, 632
        self.text(left, y, label)
        if not value:
            return
        start = right - 8 * len(value)
        after_label = left + 8 * (len(label) + 1)
        if start >= after_label:
            self.text(start, y, value)
            return
        # Long modern node counts can exceed the original numeric field.
        # Keep every digit and the fixed column edges, compressing only the value.
        mask = Image.new("1", (len(value) * 8, 16))
        for i, char in enumerate(value):
            mask.paste(self.glyph(char), (8 * i, 0))
        fitted = mask.resize((right - after_label, 16), Image.Resampling.NEAREST)
        self.image.paste(INK, (after_label, y, right, y + 16), fitted)

    @classmethod
    def book_offset(cls,offset,count,capacity=None):
        return max(0,min(offset,count-(cls.book_capacity if capacity is None else capacity)))

    @classmethod
    def book_rows(cls,app):
        # The DOS list fills the status row. Reserve it for actionable messages
        # such as pause, failure, typed move entry or a finished game.
        routine=("White to move","Black to move","White thinking","Black thinking","Monitor")
        return cls.book_capacity if not app.typed and app.banner() in routine else cls.book_capacity-1

    def draw_book_column(self,app,board,moves,offset,capacity):
        side=board.turn
        excluded={entry.move for entry in app.entries(board) if entry.manual==0 or entry.learned==0}
        for i,(move,grade) in enumerate(moves[offset:offset+capacity]):
            y=self.book_first_y+i*16
            rank=("x" if move in excluded else " ","e","2","d","c","b","a","r")[grade]
            label=app.display_move(board,move)
            x=self.book_right[side]-8*len(label)
            self.text(min(self.book_left[side],x-8),y,rank)
            self.text(x,y,label)

    @staticmethod
    def score_capacity(detailed):
        return 6 if detailed else 20

    def __init__(self, graphics_dir=None):
        if graphics_dir is None:
            from runtime_components import component_dir
            graphics_dir = component_dir() / "graphics"
        graphics_dir = Path(graphics_dir)
        super().__init__(graphics_dir / "glyphs.json")
        with Image.open(graphics_dir / "pieces.png") as pieces:
            self.atlas = pieces.convert("RGBA")
        with Image.open(graphics_dir / "menubar.png") as menubar:
            self.menubar = menubar.convert("RGB")
        with Image.open(graphics_dir / "title.png") as title:
            self.title = title.convert("RGB")

    def square_at(self,x,y, flipped):
        if not (22 <= x < 398 and 25 <= y < 401):
            return None
        col, row = (x-22)//47,(y-25)//47
        return chess.square(7-col if flipped else col, row if flipped else 7-row)

    def diagram(self, board, colors, flipped, size, highlights=(), outline="white"):
        """DOS piece artwork and square geometry for the two position inspector windows."""
        img=Image.new("RGB",(376,376))
        pen=ImageDraw.Draw(img)
        for sq in chess.SQUARES:
            f,r=chess.square_file(sq),chess.square_rank(sq)
            x=47*(7-f if flipped else f);y=47*(r if flipped else 7-r)
            dark=int((f+r)%2==0);pen.rectangle((x,y,x+46,y+46),fill=colors[dark])
            p=board.piece_at(sq)
            if p:
                u=(p.piece_type-1)*47;v=((0 if p.color else 2)+dark)*47
                tile=self.atlas.crop((u,v,u+47,v+47));img.paste(tile,(x,y),tile)
            if sq in highlights:pen.rectangle((x+1,y+1,x+45,y+45),outline=outline,width=3)
        return img.resize((size,size),Image.Resampling.NEAREST)

    def render(self, app):
        if app.showing_splash:
            return self.splash()
        self.image = Image.new("RGB",(640,480),NAVY)
        draw = ImageDraw.Draw(self.image)
        self.image.paste(self.menubar,(0,0))
        draw.rectangle((0,16,639,479),outline=SILVER,width=1)
        draw.rectangle((17,20,402,405),outline=EDGE,width=2)
        draw.rectangle((20,23,399,402),outline=EDGE,width=2)
        board=app.display_board()
        epd=app.mode=="EPD"
        held=None
        for square in chess.SQUARES:
            f, r = chess.square_file(square), chess.square_rank(square)
            left = 22 + (7-f if app.flipped else f)*47
            top = 25 + (r if app.flipped else 7-r)*47
            dark = (f+r)%2==0
            draw.rectangle((left,top,left+46,top+46), fill=app.colors[int(dark)])
            p = board.piece_at(square)
            if p:
                col = (p.piece_type-1)*47
                row = ((0 if p.color else 2) + int(dark))*47
                sprite = self.atlas.crop((col,row,col+47,row+47))
                if not epd and app.drag_position and app.drag_origin==square:held=sprite
                else:self.image.paste(sprite,(left,top),sprite)
            if not epd and (app.selected == square or (app.show_last and square in app.last_squares())):
                draw.rectangle((left+1,top+1,left+45,top+45),outline=INK if app.selected==square else EDGE,width=2)
            if not epd and app.show_targets and square in app.targets:
                draw.rectangle((left+20,top+20,left+26,top+26),outline="#ab6500",width=2)
        if held:
            x,y=app.drag_position
            left,top=x-23,y-23
            crop=(max(0,22-left),max(0,25-top),min(47,398-left),min(47,401-top))
            held=held.crop(crop)
            self.image.paste(held,(left+crop[0],top+crop[1]),held)
        if app.coords:
            for i in range(8):
                self.text(6,42+i*47,str(i+1 if app.flipped else 8-i),GREEN)
                self.text(41+i*47,407,"hgfedcba"[i] if app.flipped else "abcdefgh"[i],GREEN)
        detailed=app.prefs["detailed"]
        if epd:self.text(464,16,"EPD suite",INK)
        elif detailed:
            self.text(464,16,app.side_name(True),INK,10)
            self.text(552,16,app.side_name(False),INK,10)
            self.text(464,32,app.clock_label(True),GREEN,10)
            self.text(552,32,app.clock_label(False),GREEN,10)
        else:self.text(552,16,"M-CHESS 8")
        rows = [] if epd else app.score_rows()
        capacity=self.score_capacity(detailed)
        end=len(rows)-min(app.scrollback,max(0,len(rows)-capacity))
        start=max(0,end-capacity)
        for pos, line in enumerate(rows[start:end]):
            rank,white,black = line
            y=53+pos*16
            number=f"{rank}."
            self.text(max(408,488-8*len(number)),y,number,GREEN,10)
            self.text(504,y,white,GREEN,8)
            self.text(568,y,black,GREEN,8)
        book = [] if epd or app.job == "hint" else app.book_moves()
        if detailed:
            for label,x,y in (() if epd else self.arrows):
                direction={"forward":(1,0),"back":(-1,0),"up":(0,-1),"down":(0,1)}[label]
                dx,dy=direction
                shape=[(x+dx*u-dy*v,y+dy*u+dx*v) for u,v in
                       ((-16,-3),(4,-3),(4,-9),(17,0),(4,9),(4,3),(-16,3))]
                draw.polygon(shape,fill=SILVER,outline="#05091b")
            filled_status_row=False
            if book:
                self.text(520,160,"Book Moves")
                capacity=self.book_rows(app)
                offset=self.book_offset(app.book_scroll,len(book),capacity)
                self.draw_book_column(app,board,book,offset,capacity)
                previous_count=0
                if board.move_stack:
                    previous=board.copy(stack=1)
                    previous.pop()
                    previous_moves=app.book_moves(previous)
                    self.draw_book_column(app,previous,previous_moves,0,capacity)
                    previous_count=len(previous_moves)
                filled_status_row=capacity==self.book_capacity and max(len(book)-offset,previous_count)>=capacity
            elif app.show_search and (app.pv_words or app.has_search_info() or app.mode=="Analysis"):
                self.text(528,160,"Analysis")
                first_side=app.pv_board.turn if app.pv_board is not None else board.turn
                for i,word in enumerate(app.pv_words[:22],0 if first_side else 1):
                    self.text(504+(i%2)*64,176+16*(i//2),word,INK,8)
            if app.typed and not epd:self.text(464,400,"> "+app.typed,INK,21)
            elif not filled_status_row and app.banner():self.text(464,400,app.banner(),INK,21)
        elif not epd and app.clock_visible():
            self.text(416,385,"White " + app.clock_label(chess.WHITE))
            self.text(416,401,"Black " + app.clock_label(chess.BLACK))
        elif not epd and app.scrollback:
            self.text(416,401,"Earlier moves",GREEN)
        draw.line((2,425,637,425),fill=EDGE)
        draw.line((2,427,637,427),fill=EDGE)
        if app.show_search:
            searched = app.has_search_info()
            if searched:
                self.text(8,431,"DEPTH"); self.text(88,431,"Considering"); self.text(320,431,"Planning")
                self.text(56,431,app.depth.rjust(2),INK,3)
                self.text(184,431,app.considering,INK,17)
                self.text(392,431,app.planning,INK,10)
                self.text(8,447," ".join(app.pv_words[:8]),INK,57)
            evaluation = app.evaluation
            label, value = app.counter_fields(book)
            if not evaluation and not searched and value in ("STYLE", "BOOK"):
                evaluation = "0.00"
            elif evaluation.startswith(("+","-")):
                evaluation = evaluation[0] + " " + evaluation[1:]
            self.footer_row(431,"Evaluation",evaluation)
            self.footer_row(447,label,value)
        self.text(8,463,app.status_line(),GREEN,58)
        self.footer_row(463,*app.level_fields())
        if not detailed and app.typed and not epd:
            self.text(416,31,"> "+app.typed,INK,27)
        elif not detailed and app.banner():
            self.text(416,31,app.banner(),INK,27)
        if app.menu is not None:
            self.draw_menu(app)
        return self.image

    def splash(self):
        self.image = self.title.copy()
        return self.image

    def menu_geom(self,app):
        items=app.menus[app.menu]
        width=min(630,max(len(app.item_label(item)) for item in items)*8+28)
        x=min(MENU_X[app.menu]-8,640-width-2)
        return x,16,width,18*len(items)+6

    def draw_menu(self,app):
        draw=ImageDraw.Draw(self.image)
        idx=app.menu
        draw.rectangle((MENU_X[idx]-4,0,MENU_X[idx]+8*len(MENU_NAMES[idx])+3,15),fill=BLUE)
        self.text(MENU_X[idx],0,MENU_NAMES[idx],INK)
        x,y,w,h=self.menu_geom(app)
        draw.rectangle((x+3,y+3,x+w+3,y+h+3),fill="#080e25")
        draw.rectangle((x,y,x+w,y+h),fill=SILVER,outline=BLUE,width=1)
        for i,item in enumerate(app.menus[idx]):
            top=y+3+i*18
            selected=i==app.menu_row
            if selected:
                draw.rectangle((x+2,top,x+w-2,top+17),fill=BLUE)
            self.text(x+8,top,app.item_label(item),INK if selected else BLUE)
