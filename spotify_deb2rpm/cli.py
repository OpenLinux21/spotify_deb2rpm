"""Command-line boundary: options, workflow and error reporting."""

import argparse
import fcntl
import logging
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Never, override

from . import builder, repository
from .common import BUILD, DIST, LOG, ROOT, Failure, _, language

COMMANDS = ("check", "update", "download", "inspect", "build", "verify", "install", "clean")


class Options(argparse.Namespace):
    command: str
    lang: str
    verbose: bool
    offline: bool


class Parser(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> Never:
        hint = _("Run python3 build.py --help for usage.")
        self.exit(2, _("Error: {error}").format(error=message) + "\n" + hint + "\n")


def options(argv: list[str]) -> Options:
    lang = Parser(add_help=False, allow_abbrev=False)
    lang.add_argument("--lang", default="en", choices=["en", "zh_CN"])
    preliminary = Options()
    lang.parse_known_args(argv, namespace=preliminary)
    language(preliminary.lang)
    parser = Parser(
        prog="python3 build.py",
        usage=argparse.SUPPRESS,
        allow_abbrev=False,
        add_help=False,
        description=_("Build a Fedora 45 RPM from Spotify's signed Debian repository.")
        + "\n\n"
        + _("Usage: python3 build.py [COMMAND] [OPTIONS]"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_(
            "check     Check host tools\n"
            "update    Show the latest signed version\n"
            "download  Fetch and verify the DEB\n"
            "inspect   Check Debian and ELF dependencies\n"
            "build     Download, inspect, build and verify (default)\n"
            "verify    Check the last build and simulate installation\n"
            "install   Verify and install the last build with sudo dnf\n"
            "clean     Remove temporary build files and logs only"
        ),
    )
    group = parser.add_argument_group(_("Options"))
    group.add_argument("-h", "--help", action="help", help=_("Show this help and exit."))
    group.add_argument(
        "--lang",
        choices=["en", "zh_CN"],
        default="en",
        help=_("Output language (default: en)."),
    )
    parser.add_argument("command", nargs="?", default="build", help=argparse.SUPPRESS)
    group.add_argument(
        "--offline", action="store_true", help=_("Use signed cache only; skip DNF simulation.")
    )
    group.add_argument("-v", "--verbose", action="store_true", help=_("Show tool commands."))
    args = Options()
    parser.parse_args(argv, namespace=args)
    if args.command not in COMMANDS:
        parser.error(_("Unknown command: {command}").format(command=args.command))
    if args.command == "install" and args.offline:
        parser.error(_("Installation requires DNF. Remove --offline."))
    return args


def previous() -> Path:
    if DIST.is_dir():
        versions = [path for path in DIST.iterdir() if (path / "manifest.json").is_file()]
        if versions:
            return max(versions, key=lambda p: (p / "manifest.json").stat().st_mtime_ns)
    raise Failure(_("No previous build found. Run python3 build.py first."))


def execute(args: Options) -> int:
    if args.command == "clean":
        if BUILD.exists():
            shutil.rmtree(BUILD)
        LOG.info(_("Build directory cleared. Cache and RPMs retained."))
        return 0
    builder.check()
    if args.command == "check":
        return 0
    if args.command in ("verify", "install"):
        rpm = builder.verify(previous(), dnf=not args.offline)
        if args.command == "install":
            return subprocess.call(["sudo", "dnf", "install", str(rpm)])
        return 0
    prepare(args)
    return 0


def prepare(args: Options) -> None:
    LOG.info(_("Verifying signed Spotify metadata..."))
    pkg = repository.update(offline=args.offline)
    LOG.info("Spotify %s (%.1f MiB)", pkg.version, pkg.size / 2**20)
    if args.command == "update":
        return
    repository.download(pkg, offline=args.offline)
    if args.command != "download":
        builder.inspect(pkg)
    if args.command == "build":
        rpm = builder.build(pkg, dnf=not args.offline)
        LOG.info(_("Ready: %s"), rpm)


def main(argv: list[str]) -> int:
    try:
        args = options(argv)
        logging.basicConfig(
            level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s"
        )
        with (ROOT / ".build.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Failure(_("Another build is running in this directory.")) from exc
            return execute(args)
    except KeyboardInterrupt:
        print(_("\nCancelled."), file=sys.stderr)
        return 130
    except (Failure, OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        print(_("Error: {error}").format(error=exc), file=sys.stderr)
        return 1
