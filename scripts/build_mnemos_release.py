"""Create a Mnemos release candidate from a clean tracked source tree."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED

from install_mnemos import platform_id
from mnemos_assets import digest, fetch_model, verify_runtime

ORT_VERSION = "1.31.1"
ORT = {
    "windows-x64": ("win-x64", "zip", "5869e26bb25314375f2d5ef1877e3ea06b1543d6c710e6e4a1ec2f7177ab4b2c"),
    "linux-x64": ("linux-x64", "tgz", "c849e36a1ef3e22d4ff217b9d1ce4a3cf5b9467b975610913ae959ad5b16bdc9"),
    "linux-arm64": ("linux-aarch64", "tgz", "5317505e2da99be65f8e2775ba3c2afd6d2961fd78aba1bd8f56159f48820c78"),
    "macos-arm64": ("osx-arm64", "tgz", "2e1344a1926ee50eb25b38153cb6992c3567515aef0e677a1a520a1798896d6f"),
}


def _capture(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, text=True, encoding="utf-8").strip()


def _onnx(runtime, platform, archive_override):
    flavor, extension, checksum = ORT[platform]
    name = f"onnxruntime-{flavor}-{ORT_VERSION}.{extension}"
    with TemporaryDirectory() as directory:
        archive = archive_override or Path(directory) / name
        if not archive_override:
            with urlopen(f"https://github.com/microsoft/onnxruntime/releases/download/v{ORT_VERSION}/{name}",
                         timeout=120) as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
        if digest(archive) != checksum:
            raise ValueError("ONNX Runtime archive SHA-256 mismatch")
        library = {"windows": "onnxruntime.dll", "macos": "libonnxruntime.dylib",
                   "linux": "libonnxruntime.so"}[platform.split("-")[0]]
        notices = {"LICENSE", "ThirdPartyNotices.txt", "Privacy.md", "README.md"}
        provider_libraries = {"onnxruntime_providers_shared.dll", "libonnxruntime_providers_shared.so",
                              "libonnxruntime_providers_shared.dylib"}

        def native_member(member):
            path = Path(member.name)
            name = path.name
            if name in notices:
                return member.isfile()
            return member.isfile() and path.parent.name == "lib" and (
                name in provider_libraries or name == library
                or (library.endswith(".so") and name.startswith(f"{library}."))
                or (library.endswith(".dylib") and name.startswith("libonnxruntime.")
                    and name.endswith(".dylib"))
            )

        if extension == "zip":
            with ZipFile(archive) as package:
                members = [(Path(name), package.read(name)) for name in package.namelist()
                           if Path(name).name in notices | {library} | provider_libraries]
        else:
            with tarfile.open(archive) as package:
                members = [(Path(member.name), package.extractfile(member).read())
                           for member in package if native_member(member)]
        selected = False
        for path, data in members:
            if path.name in notices:
                (runtime / "notices/onnxruntime" / path.name).write_bytes(data)
            elif path.name not in provider_libraries:
                if selected:
                    continue
                (runtime / "lib" / library).write_bytes(data)
                selected = True
            else:
                (runtime / "lib" / path.name).write_bytes(data)
        if not selected or not notices.difference({"README.md", "Privacy.md"}).issubset(
                {p.name for p in (runtime / "notices/onnxruntime").iterdir()}):
            raise ValueError("ONNX Runtime archive is missing a required library or notice.")


def _rust_notices(source, runtime, cargo, target):
    manifest = source / "memd/Cargo.toml"
    filtered = ["--locked", "--manifest-path", str(manifest)]
    packages = json.loads(_capture(cargo, "metadata", "--format-version=1", "--filter-platform", target, *filtered))
    records = {package["id"]: package for package in packages["packages"]}
    nodes = {node["id"]: node for node in packages["resolve"]["nodes"]}
    pending = [package["id"] for package in records.values() if package["name"] == "memd"]
    visited, inventory = set(), []
    while pending:
        package_id = pending.pop()
        if package_id in visited:
            continue
        visited.add(package_id)
        pending.extend(d["pkg"] for d in nodes[package_id]["deps"]
                       if any(k["kind"] != "dev" for k in d["dep_kinds"]))
        package = records[package_id]
        if not package["source"]:
            continue
        root = Path(package["manifest_path"]).parent
        dest = runtime / "notices/rust" / f'{package["name"]}-{package["version"]}'
        dest.mkdir(parents=True)
        files = {f for f in root.rglob("*") if f.is_file() and
                 f.name.upper().startswith(("LICENSE", "COPYRIGHT", "NOTICE", "COPYING", "UNLICENSE"))}
        if not files:
            root = source / "notices" / dest.name
            files = {f for f in root.glob("*") if f.is_file()}
            if not files:
                raise ValueError(f"No redistribution notice found for {dest.name}.")
        for file in files:
            to = dest / file.relative_to(root)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, to)
        inventory.append({k: package[k] for k in ("name", "version", "license", "license_file", "repository")})
    (runtime / "notices/rust/dependencies.json").write_text(
        json.dumps(sorted(inventory, key=lambda item: (item["name"], item["version"])), indent=2),
        encoding="utf-8")
    sysroot = Path(_capture(os.environ.get("RUSTC", "rustc"), "--print", "sysroot"))
    compiler_notices = sysroot / "share/doc/rust"
    standard_library = runtime / "notices/rust-standard-library"
    shutil.copytree(compiler_notices / "licenses", standard_library / "licenses")
    shutil.copy2(compiler_notices / "COPYRIGHT-library.html", standard_library)


def build(args):
    source = args.source.resolve()
    commit = _capture("git", "rev-parse", "HEAD", cwd=source)
    if _capture("git", "status", "--porcelain", "--untracked-files=no", cwd=source):
        raise ValueError("Build from a clean source commit.")
    key = platform_id()
    args.out.mkdir(parents=True, exist_ok=True)
    binary = "memd.exe" if os.name == "nt" else "memd"
    with TemporaryDirectory(dir=args.out) as scratch:
        tree = Path(scratch) / "app"
        tree.mkdir()
        snapshot = Path(scratch) / "source.tar"
        subprocess.run(["git", "archive", "--format=tar", "-o", str(snapshot), commit, ".",
                        ":(exclude)benchmarks", ":(exclude)evals", ":(exclude)tests",
                        ":(exclude).github", ":(exclude)memd/tests"],
                       cwd=source, check=True)
        with tarfile.open(snapshot) as archive:
            excluded = {"benchmarks", "evals", "tests", ".github"}
            archive.extractall(tree, (m for m in archive if m.name.split("/")[0] not in excluded
                                      and not m.name.startswith("memd/tests/")), filter="data")
        runtime = tree / "mnemos-runtime"
        for folder in ("bin", "lib", "notices/onnxruntime"):
            (runtime / folder).mkdir(parents=True)
        shutil.copy2(args.daemon, runtime / "bin" / binary)
        (runtime / "bin" / binary).chmod(0o755)
        _onnx(runtime, key, args.ort_archive)
        _rust_notices(source, runtime, args.cargo, args.target)
        fetch_model(runtime / "model")
        shutil.copytree(source / "notices/minilm", runtime / "notices/minilm")
        checksums = {file.relative_to(runtime).as_posix(): digest(file)
                     for folder in ("bin", "lib") for file in (runtime / folder).iterdir()}
        (runtime / "runtime.json").write_text(json.dumps(checksums, indent=2), encoding="utf-8")
        verify_runtime(runtime)
        (tree / "mnemos-version").write_text(args.version + "\n", encoding="utf-8")
        (tree / "mnemos-release.json").write_text(
            json.dumps({"platform": key, "commit": commit, "version": args.version}), encoding="utf-8")
        out = args.out / f"mnemos-{args.version}-{key}.zip"
        private_names = {".env", "auth.json", "state.db", "memories.db", "learning.db",
                         "review_queue.sqlite3"}
        with ZipFile(out, "w", compression=ZIP_DEFLATED, compresslevel=3,
                     strict_timestamps=False) as bundle:
            for path in sorted(tree.rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts:
                    if path.name.casefold() in private_names:
                        raise ValueError(f"Private profile file in source bundle: {path.relative_to(tree)}")
                    bundle.write(path, Path("app") / path.relative_to(tree))
        checksum = digest(out)
        out.with_suffix(".zip.sha256").write_text(f"{checksum}  {out.name}\n", encoding="utf-8")
        shutil.copy2(source / "scripts/install_mnemos.py", args.out / "install_mnemos.py")
        shutil.copy2(source / "scripts/install_mnemos.ps1", args.out / "install_mnemos.ps1")
        print(f"{out} ({out.stat().st_size} bytes, SHA-256 {checksum}, source {commit})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--daemon", type=Path, required=True)
    parser.add_argument("--ort-archive", type=Path)
    parser.add_argument("--cargo", default="cargo")
    parser.add_argument("--target", required=True)
    parser.add_argument("--version", required=True)
    build(parser.parse_args())


if __name__ == "__main__":
    main()
