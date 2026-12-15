"""Run candidate checks with an empty data root and installed PATH."""
from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from install_mnemos import digest, platform_id
from mnemos_chat_fixture import verify_chat


def make_upgrade_fixture(archive, output):
    """Exercise replacement of a running Windows executable across versions."""
    version = "1.0.0.dev999999999"
    with ZipFile(archive) as original, ZipFile(output, "w") as upgraded:
        manifest_path = "app/mnemos-runtime/runtime.json"
        manifest = json.loads(original.read(manifest_path))
        daemon_path = "app/mnemos-runtime/bin/memd.exe"
        updated_daemon = original.read(daemon_path) + b"mnemos upgrade fixture" if os.name == "nt" else None
        if updated_daemon is not None:
            manifest["bin/memd.exe"] = hashlib.sha256(updated_daemon).hexdigest()
        for entry in original.infolist():
            data = original.read(entry)
            if entry.filename == daemon_path and updated_daemon is not None:
                data = updated_daemon
            elif entry.filename == manifest_path and updated_daemon is not None:
                data = json.dumps(manifest).encode()
            elif entry.filename == "app/mnemos-version":
                data = (version + "\n").encode()
            elif entry.filename == "app/mnemos-release.json":
                metadata = json.loads(data)
                metadata["version"] = version
                data = json.dumps(metadata).encode()
            upgraded.writestr(entry, data)
    return version, digest(output)


def main():
    dist = Path(sys.argv[1]).resolve()
    (archive,) = dist.glob(f"mnemos-*-{platform_id()}.zip")
    checksum = archive.with_suffix(".zip.sha256").read_text().split()[0]
    installer = dist / "install_mnemos.py"
    retained = os.environ.get("MNEMOS_SMOKE_ROOT")
    from contextlib import nullcontext
    location = nullcontext(retained) if retained else tempfile.TemporaryDirectory(
        prefix="mnemos-install-", ignore_cleanup_errors=True)
    with location as task:
        root = Path(task)
        root.mkdir(parents=True, exist_ok=True)
        prefix = root / "app"
        home = root / "profile"
        env = dict(os.environ, MNEMOS_HOME=str(home), HERMES_HOME=str(root / "other-hermes"))
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env["PATH"] = os.pathsep.join((str(prefix / "bin"), env["PATH"]))

        def run(*args):
            result = subprocess.run(args, cwd=root, env=env, capture_output=True,
                                    text=True, encoding="utf-8", timeout=900)
            if result.returncode:
                daemon_log = home / "logs/memd.log"
                if daemon_log.is_file():
                    print(daemon_log.read_text(encoding="utf-8", errors="replace")[-8000:],
                          file=sys.stderr)
                result.check_returncode()
            return result

        install = [sys.executable, str(installer), "--prefix", str(prefix),
                   "--archive", str(archive), "--sha256", checksum]
        for _ in range(2):
            try:
                run(*install)
            except subprocess.CalledProcessError as exc:
                print(exc.stdout)
                print(exc.stderr, file=sys.stderr)
                raise

        cli = shutil.which("mnemos", path=env["PATH"])
        assert cli and Path(cli).parent == prefix / "bin"
        assert "Mnemos Agent" in run(cli, "--version").stdout
        assert "usage: mnemos" in run(cli, "--help").stdout
        with ThreadPoolExecutor(max_workers=4) as workers:
            initialized = list(workers.map(lambda _: run(cli, "memory", "setup"), range(4)))
        assert all("healthy" in result.stdout for result in initialized)
        settings_file = home / "memd.json"
        config_file = home / "config.yaml"
        pointer = home / "memd/model.json"
        model_pointer = pointer.read_bytes()
        settings = json.loads(settings_file.read_text(encoding="utf-8"))
        assert settings["decoupled_storage"] and settings["search_note_asks_only"]
        assert settings["semantic_storage_chars"] == 200_000
        assert not (root / "other-hermes").exists()
        assert "minilm-int8" in pointer.read_text(encoding="utf-8")
        config = config_file.read_text(encoding="utf-8")
        assert all(term in config for term in ("review_request: lean", "background_save_guard: capacity", "provider: prime"))
        settings["semantic_storage_chars"] = 205_000
        settings_file.write_text(json.dumps(settings), encoding="utf-8")
        assert "healthy" in run(cli, "memory", "setup").stdout
        assert json.loads(settings_file.read_text(encoding="utf-8")) == settings
        assert config_file.read_text(encoding="utf-8") == config
        assert pointer.read_bytes() == model_pointer
        run(sys.executable, str(installer), "--prefix", str(prefix), "--activate", checksum)
        chat_home = root / "chat-profile"

        def upgrade():
            upgrade_zip = root / "upgrade-fixture.zip"
            version, replacement = make_upgrade_fixture(archive, upgrade_zip)
            run(sys.executable, str(installer), "--prefix", str(prefix),
                "--archive", str(upgrade_zip), "--sha256", replacement)
            assert version in run(cli, "--version").stdout
            executable = "Scripts/python.exe" if os.name == "nt" else "bin/python"
            return prefix / "versions" / replacement / "env" / executable

        verify_chat(cli, root, chat_home, env, between_sessions=upgrade)
        assert json.loads(settings_file.read_text(encoding="utf-8")) == settings
        assert pointer.read_bytes() == model_pointer
        run(sys.executable, str(installer), "--prefix", str(prefix), "--uninstall")
        assert not Path(cli).exists() and pointer.exists()
        assert not (prefix / "versions").exists()
        assert (chat_home / "memd/memories.db").is_file()
        if os.name == "nt":
            assert (chat_home / "memd/memd.exe").read_bytes().endswith(b"mnemos upgrade fixture")
        print("Clean installation, PATH, CLI, INT8 daemon, repeat setup, activation, and uninstall passed.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as failure:
        print(failure.stdout)
        print(failure.stderr, file=sys.stderr)
        raise
