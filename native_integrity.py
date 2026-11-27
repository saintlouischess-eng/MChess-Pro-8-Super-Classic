"""Validate native runtime bytes against the pinned build manifest without loading a compiler or downloader."""
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "native-build.lock.json").read_text(encoding="utf-8"))
ENGINE = "MChess-Pro-8-Super-Classic-Win64.exe"
BOOK = "book_display.dll"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}: expected SHA-256 {expected}, got {actual}")


def verify_component(path, name=None):
    """Return the actual file SHA-256. Reject any unexpected component contents."""
    path = Path(path)
    name = name or path.name
    if name == BOOK:
        digest = sha256(path)
        verify(digest, LOCK["components"][BOOK], name)
        return digest
    if name != ENGINE:
        raise ValueError(f"Unknown Classic component: {name}")
    metadata = LOCK["engine_linker_metadata"]
    if path.stat().st_size != metadata["file_size"]:
        raise ValueError(f"Unexpected Classic engine size: {path}")
    data = bytearray(path.read_bytes())
    actual = hashlib.sha256(data).hexdigest()
    # LLD varies three copies of its timestamp and eight bytes of its CodeView
    # PDB identifier across checkout paths. All other bytes must match Classic.
    timestamps = [data[i:i+4] for i in metadata["timestamp_offsets"]]
    if any(timestamp != timestamps[0] for timestamp in timestamps):
        raise ValueError(f"Inconsistent Classic engine linker timestamps: {path}")
    for offset in metadata["timestamp_offsets"]:
        data[offset:offset+4] = bytes(4)
    offset = metadata["pdb_identifier_offset"]
    data[offset:offset+8] = bytes(8)
    verify(hashlib.sha256(data).hexdigest(), metadata["normalized_sha256"], name)
    return actual
