"""Locate the optional Rust engine/server (built with `cargo build --release` in rust/)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_EXE = ".exe" if os.name == "nt" else ""


def binary(name: str) -> str:
    """Path of a built Rust binary, or "" so the caller falls back to Node/Python."""
    path = ROOT / "rust" / "target" / "release" / (name + _EXE)
    return str(path) if path.is_file() else ""


def engine() -> str:
    """The Rust engine, only when its ONNX Runtime library can be located."""
    exe = binary("tmvoice-engine")
    if not exe:
        return ""
    lib = "onnxruntime.dll" if os.name == "nt" else "libonnxruntime.so"
    if os.environ.get("ORT_DYLIB_PATH") or (Path(exe).parent / lib).is_file():
        return exe
    return ""
