"""Pinned embedding inputs and integrity checks for Mnemos runtime assets."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

MODEL_REVISION = "minilm-int8-751bff37182d"
MODEL_SOURCE = "https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9"
MODEL_FILES = {
    "onnx/model_int8.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
    "config.json": "7135149f7cffa1a573466c6e4d8423ed73b62fd2332c575bf738a0d033f70df7",
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
    "tokenizer_config.json": "9261e7d79b44c8195c1cada2b453e55b00aeb81e907a6664974b4d7776172ab3",
    "special_tokens_map.json": "b6d346be366a7d1d48332dbc9fdf3bf8960b5d879522b7799ddba59e76237ee3",
}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_if_changed(source: Path, target: Path) -> None:
    if target.exists() and digest(source) == digest(target):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        staged = Path(stream.name)
    try:
        shutil.copy2(source, staged)
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


def fetch_model(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for remote, expected in MODEL_FILES.items():
        name = "model.onnx" if remote.startswith("onnx/") else remote
        dest = directory / name
        if dest.is_file() and digest(dest) == expected:
            continue
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
            staged = Path(stream.name)
            try:
                with urlopen(f"{MODEL_SOURCE}/{remote}", timeout=90) as response:
                    shutil.copyfileobj(response, stream)
                stream.close()
                if digest(staged) != expected:
                    raise ValueError(f"Checksum mismatch for {remote}")
                staged.replace(dest)
            finally:
                stream.close()
                staged.unlink(missing_ok=True)


def verify_runtime(root: Path) -> None:
    manifest = json.loads((root / "runtime.json").read_text(encoding="utf-8"))
    binary = "memd.exe" if os.name == "nt" else "memd"
    library = {"nt": "onnxruntime.dll"}.get(os.name)
    if library is None:
        import sys
        library = "libonnxruntime.dylib" if sys.platform == "darwin" else "libonnxruntime.so"
    for relative in (f"bin/{binary}", f"lib/{library}"):
        if digest(root / relative) != manifest[relative]:
            raise ValueError(f"Checksum mismatch for {relative}")
    for remote, expected in MODEL_FILES.items():
        name = "model.onnx" if remote.startswith("onnx/") else remote
        if digest(root / "model" / name) != expected:
            raise ValueError(f"Checksum mismatch for {name}")
