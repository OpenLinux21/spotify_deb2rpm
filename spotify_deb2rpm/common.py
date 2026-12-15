"""Shared paths, diagnostics and external tool execution."""

import gettext
import hashlib
import logging
import os
import shlex
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "cache"
BUILD = ROOT / "build"
DIST = ROOT / "dist"
LOG = logging.getLogger("spotify")
_catalog = gettext.NullTranslations()


def language(code: str) -> None:
    global _catalog
    _catalog = (
        gettext.translation("spotify", ROOT / "locale", languages=[code])
        if code == "zh_CN"
        else gettext.NullTranslations()
    )


def _(text: str) -> str:
    return _catalog.gettext(text)


class Failure(Exception):
    """Expected, actionable failure suitable for display without a traceback."""


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(*args: str, cwd: Path = ROOT, log: Path | None = None) -> str:
    LOG.debug("$ %s", shlex.join(args))
    result = subprocess.run(
        args,
        cwd=cwd,
        env={**os.environ, "LC_ALL": "C"},
        capture_output=True,
        text=True,
        errors="replace",
        timeout=1800,
        check=False,
    )
    output = result.stdout + result.stderr
    if log is not None:
        log.write_text(output, encoding="utf-8")
    if result.returncode:
        detail = "\n".join(output.strip().splitlines()[-10:])
        if log is not None:
            detail += f"\n{log}"
        raise Failure(
            _("{tool} failed (exit {code}):\n{detail}").format(
                tool=args[0], code=result.returncode, detail=detail
            )
        )
    return result.stdout
