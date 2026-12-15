"""Inspect upstream archives and build RPMs in a disposable build tree."""

import json
import os
import platform
import re
import shutil
import subprocess
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .common import BUILD, DIST, LOG, ROOT, Failure, _, digest, run
from .repository import Package, fields

TEMPLATE = ROOT / "templates/spotify-client.spec.in"
TOOLS = ("ar", "tar", "readelf", "gpgv", "rpmbuild", "rpm", "dnf", "desktop-file-validate")
DEPENDS = {
    "libc6 (>= 2.39)",
    "libasound2",
    "libatk-bridge2.0-0",
    "libatomic1",
    "libgbm1",
    "libglib2.0-0",
    "libgtk-3-0",
    "libnss3",
    "libxshmfence1",
    "libxss1",
    "libxtst6",
    "xdg-utils",
    "libayatana-appindicator3-1",
}


def check() -> None:
    os_info = platform.freedesktop_os_release()
    if (os_info["ID"], os_info.get("VERSION_ID"), platform.machine()) != (
        "fedora",
        "45",
        "x86_64",
    ):
        raise Failure(_("Only Fedora 45 x86_64 is supported."))
    missing = [tool for tool in TOOLS if not shutil.which(tool)]
    if missing:
        raise Failure(
            _("Missing tools: {tools}. See README for the dnf command.").format(
                tools=", ".join(missing)
            )
        )
    if run("rpm", "--eval", "%{?dist}").strip() != ".fc45":
        raise Failure(_("Install redhat-rpm-config for Fedora 45."))
    LOG.info(_("Fedora 45 x86_64: required tools available."))


def check_control(text: str, pkg: Package) -> None:
    control = fields(text)
    expected = {
        "Package": "spotify-client",
        "Version": "1:" + pkg.version,
        "Architecture": "amd64",
        "Depends": pkg.depends,
        "Recommends": pkg.recommends,
    }
    if not expected.items() <= control.items():
        raise Failure(_("DEB control data differs from the signed index."))
    deps = {part.strip() for part in pkg.depends.split(",")}
    codecs = {f"libav{lib}{abi}" for lib in ("codec", "format") for abi in (58, 60, 61)}
    if (
        deps != DEPENDS
        or set(re.split(r"\s*[,|]\s*", pkg.recommends)) != codecs
        or "Pre-Depends" in control
    ):
        raise Failure(_("Upstream dependencies changed. Review the SPEC before building."))


def inspect(pkg: Package) -> None:
    BUILD.mkdir(exist_ok=True)
    LOG.info(_("Inspecting Debian metadata and ELF libraries..."))
    with TemporaryDirectory(dir=BUILD) as tmp:
        path = Path(tmp)
        run("ar", "x", str(pkg.local), "control.tar.gz", "data.tar.gz", cwd=path)
        control = run("tar", "-xzOf", "control.tar.gz", "./control", cwd=path)
        check_control(control, pkg)
        run("tar", "-xzf", "data.tar.gz", "--no-same-owner", "usr/share/spotify", cwd=path)
        app = path / "usr/share/spotify"
        binary = run("readelf", "-d", str(app / "spotify"))
        if "[$ORIGIN]" not in binary or not (app / "libcef.so").is_file():
            raise Failure(_("Upstream library layout changed. Review the SPEC."))
        libs = sorted(app.glob("lib*.so*"))
        tables = binary + run("readelf", "-d", *map(str, libs))
        needed = set(re.findall(r"NEEDED.*?\[([^]]+)\]", tables))
        external = sorted(needed - {lib.name for lib in libs})
        LOG.info(_("Private libraries: %s"), ", ".join(lib.name for lib in libs))
        LOG.info(_("External ELF dependencies: %d (use --verbose for details)"), len(external))
        LOG.debug("%s", ", ".join(external))
        LOG.info(_("Recommended codecs: %s"), pkg.recommends)


def render_spec(pkg: Package) -> str:
    weekday, day, month, year = format_datetime(datetime.now(UTC)).split()[:4]
    date = f"{weekday.rstrip(',')} {month} {day} {year}"
    return (
        TEMPLATE.read_text(encoding="utf-8")
        .replace("@VERSION@", pkg.version)
        .replace("@SHA256@", pkg.sha256)
        .replace("@DATE@", date)
    )


def artifact(folder: Path, arch: str) -> Path:
    files = list(folder.glob(f"spotify-client-*.{arch}.rpm"))
    if len(files) != 1:
        raise Failure(
            _("Expected one {arch} RPM in {folder}. Run build first.").format(
                arch=arch, folder=folder
            )
        )
    return files[0]


def transaction(rpm: Path) -> None:
    # DNF5 returns 1 for both a failed resolution and an intentional --assumeno.
    result = subprocess.run(
        ["dnf", "--assumeno", "install", str(rpm)],
        env={**os.environ, "LC_ALL": "C"},
        text=True,
        capture_output=True,
        timeout=300,
        check=False,
    )
    output = result.stdout + result.stderr
    LOG.debug("%s", output)
    cancelled = "Transaction Summary:" in output and "Operation aborted by the user." in output
    if result.returncode and not (result.returncode == 1 and cancelled):
        raise Failure(
            _("DNF could not resolve the transaction:\n{output}").format(output=output.strip())
        )
    LOG.info(_("DNF dependency check passed. No changes were made."))


def checksums(folder: Path) -> str:
    paths = (artifact(folder, arch) for arch in ("x86_64", "src"))
    return "".join(f"{digest(path)}  {path.name}\n" for path in paths)


def verify(folder: Path, *, dnf: bool) -> Path:
    rpm = artifact(folder, "x86_64")
    srpm = artifact(folder, "src")
    if checksums(folder) != (folder / "SHA256SUMS").read_text(encoding="utf-8"):
        raise Failure(_("RPM checksum mismatch. Rebuild before installing."))
    run("rpm", "-K", "--nosignature", str(rpm), str(srpm))
    provides = run("rpm", "-qp", "--provides", str(rpm))
    requires = run("rpm", "-qpR", str(rpm))
    files = run("rpm", "-qpl", str(rpm)).splitlines()
    if (
        "libcef.so" in requires
        or re.search("^lib.*\\.so", provides, re.M)
        or "/usr/bin/spotify" not in files
        or "/usr/lib64/spotify/libcef.so" not in files
        or any("/apt-keys" in name for name in files)
    ):
        raise Failure(_("Unexpected RPM file list or private library dependencies."))
    LOG.info(_("RPM digests, files and library metadata verified."))
    if dnf:
        transaction(rpm)
    return rpm


def build(pkg: Package, *, dnf: bool) -> Path:
    if shutil.disk_usage(ROOT).free < 2 * 1024**3:
        raise Failure(_("At least 2 GiB of free disk space is required."))
    BUILD.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=BUILD) as tmp:
        top = Path(tmp)
        (top / "SOURCES").mkdir()
        (top / "SOURCES" / pkg.filename).symlink_to(pkg.local)
        spec = top / "spotify-client.spec"
        spec.write_text(render_spec(pkg), encoding="utf-8")
        LOG.info(_("Building RPM and SRPM. Log: %s"), BUILD / "rpmbuild.log")
        run(
            "rpmbuild",
            "--define",
            f"_topdir {top}",
            "--define",
            "_binary_payload w6.zstdio",
            "-ba",
            str(spec),
            log=BUILD / "rpmbuild.log",
        )
        out = top / "out"
        out.mkdir()
        rpm = artifact(top / "RPMS/x86_64", "x86_64")
        srpm = artifact(top / "SRPMS", "src")
        for path in (rpm, srpm, spec):
            path.replace(out / path.name)
        (out / "SHA256SUMS").write_text(checksums(out), encoding="utf-8")
        manifest = {
            "version": pkg.version,
            "source": pkg.remote,
            "sha256": pkg.sha256,
            "rpm": rpm.name,
            "srpm": srpm.name,
            "dnf": dnf,
        }
        (out / "manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        verify(out, dnf=dnf)
        target = DIST / pkg.version
        target.mkdir(parents=True, exist_ok=True)
        for path in out.iterdir():
            path.replace(target / path.name)
        return target / rpm.name
