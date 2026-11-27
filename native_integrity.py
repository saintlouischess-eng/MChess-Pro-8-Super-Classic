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


def verify_component(path, name=None, *, allow_previous=True):
    """Return the actual file SHA-256. Reject any unexpected component contents."""
    path = Path(path)
    name = name or path.name
    if name == BOOK:
        digest = sha256(path)
        verify(digest, LOCK["components"][BOOK], name)
        return digest
    if name != ENGINE:
        raise ValueError(f"Unknown Classic component: {name}")
    candidates = [LOCK["engine_linker_metadata"]]
    if allow_previous:
        candidates.extend(LOCK.get("previous_engine_linker_metadata", []))
    size = path.stat().st_size
    candidates = [metadata for metadata in candidates if metadata["file_size"] == size]
    if not candidates:
        raise ValueError(f"Unexpected Classic engine size: {path}")
    data = path.read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    # LLD varies three copies of its timestamp and eight bytes of its CodeView
    # PDB identifier across checkout paths. All other bytes must match Classic.
    for metadata in candidates:
        offsets = metadata["timestamp_offsets"]
        if any(data[i:i+4] != data[offsets[0]:offsets[0]+4] for i in offsets):
            continue
        normalized = bytearray(data)
        for offset in offsets:
            normalized[offset:offset+4] = bytes(4)
        offset = metadata["pdb_identifier_offset"]
        normalized[offset:offset+8] = bytes(8)
        if hashlib.sha256(normalized).hexdigest() == metadata["normalized_sha256"]:
            return actual
    raise ValueError(f"Unexpected Classic engine fingerprint: {path}")
