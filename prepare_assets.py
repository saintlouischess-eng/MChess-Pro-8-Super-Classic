"""Generate distributable app assets. Local DOS artwork is handled by provision_graphics."""
from pathlib import Path
import csv
import json
import math
import struct
import wave
import chess
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"

def app_icon():
    """An original four-square app icon, generated without imported graphics."""
    ASSETS.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, 123, 123), radius=24, fill="#162c43")
    for row in range(2):
        for col in range(2):
            x, y = 29 + col * 38, 29 + row * 38
            fill = "#eeb95d" if row == col else "#76b9cb"
            draw.rectangle((x, y, x + 31, y + 31), fill=fill)
    image.save(ASSETS / "app.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128)])

def openings():
    data = {}
    for file in sorted(ASSETS.glob("?.tsv")):
        with file.open(encoding="utf-8") as stream:
            for entry in csv.DictReader(stream, delimiter="\t"):
                board = chess.Board()
                for token in entry["pgn"].split():
                    if not token.endswith("."):
                        board.push_san(token)
                key = board.epd()
                data[key] = [entry["eco"], entry["name"], " ".join(m.uci() for m in board.move_stack)]
    if len(data) < 1000:
        raise ValueError("Incomplete opening tables")
    (ASSETS / "eco.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def sounds():
    clips = {"human":[(587.33,.145)],"computer":[(783.99,.145)],
             "move":[(760,.035)],"capture":[(870,.032),(490,.046)],
             "check":[(890,.04),(1180,.06)],"castle":[(620,.028),(790,.036)],
             "promotion":[(660,.04),(830,.04),(990,.07)],
             "end":[(880,.07),(660,.08),(440,.14)],"error":[(220,.055)]}
    folder = ASSETS/"sounds"
    folder.mkdir(exist_ok=True)
    for name,notes in clips.items():
        pcm=bytearray()
        for hz,seconds in notes:
            n=round(22050*seconds)
            for i in range(n):
                phase=2*math.pi*hz*i/22050
                envelope=min(1,i/65,(n-i)/100)
                amplitudes=({"human":(1,.42,.22,.10,.03),"computer":(1,.31,.12,.035,.005)}
                            .get(name,(1,1/3,1/5,1/7,0)))
                value=sum(a*math.sin(phase*h) for a,h in zip(amplitudes,(1,3,5,7,9)) if hz*h<10000)
                pcm.extend(struct.pack("<h",int(4900*envelope*value)))
            pcm.extend(bytes(2*180))
        with wave.open(str(folder/(name+".wav")),"wb") as f:
            f.setparams((1,2,22050,0,"NONE","not compressed"))
            f.writeframes(pcm)


if __name__ == "__main__":
    app_icon()
    openings()
    sounds()
