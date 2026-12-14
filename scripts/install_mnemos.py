"""Install a checksum-pinned Mnemos application archive into a user prefix."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def platform_id() -> str:
    system = {"Windows": "windows", "Darwin": "macos", "Linux": "linux"}.get(platform.system())
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        platform.machine().lower())
    if (system, arch) not in {("windows", "x64"), ("macos", "arm64"),
                               ("linux", "x64"), ("linux", "arm64")}:
        raise ValueError(f"No prebuilt Mnemos candidate for {platform.system()} {platform.machine()}.")
    return f"{system}-{arch}"


def _open_archive(location: str):
    if location.startswith("https://"):
        return urlopen(location, timeout=120)
    return Path(location).expanduser().open("rb")


def _extract(archive: Path, dest: Path):
    with ZipFile(archive) as bundle:
        for member in bundle.infolist():
            output = (dest / member.filename).resolve()
            if not output.is_relative_to(dest):
                raise ValueError(f"Unsafe archive member: {member.filename}")
            if member.is_dir():
                output.mkdir(parents=True, exist_ok=True)
                continue
            output.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(member) as source, output.open("wb") as target:
                shutil.copyfileobj(source, target)
            mode = (member.external_attr >> 16) & 0o777
            if mode and os.name != "nt":
                output.chmod(mode)


def _launcher(prefix: Path) -> Path:
    return prefix / "bin" / ("mnemos.cmd" if os.name == "nt" else "mnemos")


OWNER = ".mnemos-installation"


@contextmanager
def _changing_installation(prefix: Path):
    lock = prefix / ".installing"
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise ValueError(f"An installation operation is in progress at {lock}.") from exc
    try:
        yield
    finally:
        lock.rmdir()


def _claim_prefix(prefix: Path):
    prefix.mkdir(parents=True, exist_ok=True)
    marker = prefix / OWNER
    if marker.is_file():
        return
    if any(prefix.iterdir()):
        raise ValueError("Choose an empty Mnemos installation prefix.")
    marker.touch(exist_ok=True)


def _uninstall(prefix: Path, purge_runtime: bool):
    if not (prefix / OWNER).is_file():
        raise ValueError("This prefix has no Mnemos installation marker.")
    for name in ("versions", "runtime", "dependency-cache", "pm-bootstrap"):
        if name != "versions" and not purge_runtime:
            continue
        target = prefix / name
        if target.exists():
            if target.resolve() != target:
                raise ValueError(f"Application directory resolves outside its prefix: {target}")
            shutil.rmtree(target)
    _launcher(prefix).unlink(missing_ok=True)
    print("Mnemos application and launcher removed. Profile data is separate.")


def _activate(prefix: Path, checksum: str):
    if not (prefix / OWNER).is_file():
        raise ValueError("This prefix has no Mnemos installation marker.")
    if not re.fullmatch("[0-9a-f]{64}", checksum):
        raise ValueError("An installed archive SHA-256 is required.")
    target = prefix / "versions" / checksum
    if not (target / "installed").is_file():
        raise ValueError("That application version is not installed.")
    python = target / "env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        raise ValueError("The installed Python runtime is missing.")
    _publish_launcher(prefix, target / "app", python)


def _publish_launcher(prefix: Path, source: Path, python: Path):
    bootstrap = "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('hermes_cli.mnemos',run_name='__main__')"
    command = [str(python), "-I", "-c", bootstrap, str(source)]
    if os.name == "nt":
        if "%" in str(prefix):
            raise ValueError("The installation prefix must not contain a percent sign on Windows.")
        content = '@echo off\n' + subprocess.list2cmdline(command) + ' %*\n'
    else:
        content = "#!/bin/sh\nexec " + shlex.join(command) + ' "$@"\n'
    launcher = _launcher(prefix)
    launcher.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=launcher.parent, delete=False) as stream:
        staged = Path(stream.name)
        stream.write(content.encode("utf-8"))
    try:
        if os.name != "nt":
            staged.chmod(0o755)
        staged.replace(launcher)
    finally:
        staged.unlink(missing_ok=True)


def install(location: str, checksum: str, prefix: Path):
    if not re.fullmatch("[0-9a-f]{64}", checksum):
        raise ValueError("Supply the published SHA-256 for this platform archive.")
    platform_key = platform_id()
    _claim_prefix(prefix)
    with _changing_installation(prefix):
        _install_candidate(location, checksum, prefix, platform_key)


def _install_candidate(location: str, checksum: str, prefix: Path, platform_key: str):
    versions = prefix / "versions"
    versions.mkdir(exist_ok=True)
    target = versions / checksum
    source = target / "app"
    receipt = target / "installed"
    if not receipt.exists():
        if target.exists():
            if target.is_symlink() or target.resolve().parent != versions.resolve():
                raise ValueError(f"Candidate path resolves outside the installation: {target}")
            shutil.rmtree(target)
        target.mkdir()
        with tempfile.TemporaryDirectory(dir=prefix) as scratch:
            download = Path(scratch) / "release.zip"
            with _open_archive(location.replace("{platform}", platform_key)) as incoming, download.open("wb") as out:
                shutil.copyfileobj(incoming, out)
            if digest(download) != checksum:
                raise ValueError("Application archive SHA-256 mismatch.")
            _extract(download, target)
        product = json.loads((source / "mnemos-release.json").read_text(encoding="utf-8"))
        if product["platform"] != platform_key:
            raise ValueError(f"Archive targets {product['platform']}; this system is {platform_key}.")
        # PM owns the Python interpreter and installs exactly the source lock.
        env = os.environ.copy()
        env.pop("HERMES_INSTALL_ROOT", None)
        env["HERMES_HOME"] = str(prefix / "pm-bootstrap")
        # An installed Windows interpreter can keep its directory open while a
        # new candidate is built. PM must never replace the previous runtime.
        env["HERMES_RUNTIME_DIR"] = str(target / "runtime")
        build = [sys.executable, "-m", "pm.build_env", "--source", str(source),
                 "--out", str(target / "env"), "--cache", str(prefix / "dependency-cache"),
                 "--no-install-project"]
        subprocess.run(build, cwd=source, env=env, check=True)
        receipt.touch()
    _activate(prefix, checksum)
    print(f"Installed Mnemos. Add {prefix / 'bin'} to PATH, then run mnemos.")


def main():
    default = (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "MnemosApp" if os.name == "nt"
               else Path.home() / ".local/share/mnemos-app")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, default=default)
    parser.add_argument("--archive", help="Local bundle or HTTPS URL with optional {platform}")
    parser.add_argument("--sha256")
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--uninstall", action="store_true", help="Remove the application and launcher")
    operation.add_argument("--activate", help="Switch to a previously installed archive SHA-256")
    parser.add_argument("--purge-runtime", action="store_true", help="Also remove managed downloads with --uninstall")
    args = parser.parse_args()
    prefix = args.prefix.expanduser().resolve()
    try:
        if args.uninstall:
            if not (prefix / OWNER).is_file():
                raise ValueError("This prefix has no Mnemos installation marker.")
            with _changing_installation(prefix):
                _uninstall(prefix, args.purge_runtime)
        elif args.activate:
            with _changing_installation(prefix):
                _activate(prefix, args.activate.lower())
        elif args.archive and args.sha256:
            install(args.archive, args.sha256.lower(), prefix)
        else:
            parser.error("--archive and --sha256 are required")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Mnemos installation failed: {exc}\n")


if __name__ == "__main__":
    main()
