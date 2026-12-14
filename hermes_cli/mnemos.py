"""Mnemos product entry point for the existing agent CLI."""
from __future__ import annotations

import os
from pathlib import Path
import sys

PRODUCT = "Mnemos Agent"


def enabled() -> bool:
    return os.environ.get("MNEMOS_LAUNCH") == "1"


def command_name() -> str:
    """Executable name for commands shown to the current terminal user."""
    return "mnemos" if enabled() else "hermes"


def product_name(*, short: bool = False) -> str:
    """Display name for the current terminal product."""
    if enabled():
        return "Mnemos" if short else PRODUCT
    return "Hermes" if short else "Hermes Agent"


def version() -> str:
    stamp = Path(__file__).resolve().parents[1] / "mnemos-version"
    return stamp.read_text(encoding="utf-8").strip() if stamp.is_file() else "1.0.0.dev0"


def main():
    from hermes_constants import _get_platform_default_hermes_home

    inherited_home = _get_platform_default_hermes_home().resolve()
    default = inherited_home.with_name("Mnemos" if os.name == "nt" else ".mnemos")
    root = Path(os.environ.get("MNEMOS_HOME") or default).expanduser().resolve()
    if root.is_relative_to(inherited_home) or inherited_home.is_relative_to(root):
        print("Mnemos needs a data directory separate from Hermes. Set MNEMOS_HOME.", file=sys.stderr)
        return 2
    os.environ["MNEMOS_LAUNCH"] = "1"
    os.environ["MNEMOS_HOME"] = os.environ["HERMES_HOME"] = str(root)
    os.environ.pop("HERMES_INSTALL_ROOT", None)
    os.environ.pop("HERMES_RUNTIME_DIR", None)
    from hermes_cli.main import main as run_cli

    return run_cli()


if __name__ == "__main__":
    raise SystemExit(main())
