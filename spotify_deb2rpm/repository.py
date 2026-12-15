"""Authenticate the signed APT index before trusting filenames or downloading payloads."""

import http.client
import re
import socket
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .common import CACHE, LOG, ROOT, Failure, _, digest, run

HOST = "repository.spotify.com"
INDEX = "non-free/binary-amd64/Packages"
FINGERPRINT = "E1096BCBFF6D418796DE78515384CE82BA52C83A"
KEY = ROOT / "keys" / "spotify.gpg"


@dataclass(frozen=True)
class Package:
    version: str
    size: int
    sha256: str
    depends: str
    recommends: str

    @property
    def filename(self) -> str:
        return f"spotify-client_{self.version}_amd64.deb"

    @property
    def remote(self) -> str:
        return "pool/non-free/s/spotify-client/" + self.filename

    @property
    def local(self) -> Path:
        return CACHE / self.filename


def fields(stanza: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in stanza.splitlines():
        if line.startswith((" ", "\t")):
            continue
        key, sep, value = line.partition(":")
        if not sep or key in result:
            raise Failure(_("Malformed Debian metadata."))
        result[key] = value.strip()
    return result


def parse_index(text: str) -> Package:
    records = (fields(block) for block in text.strip().split("\n\n"))
    matches = [
        row
        for row in records
        if row.get("Package") == "spotify-client" and row.get("Architecture") == "amd64"
    ]
    if len(matches) != 1:
        raise Failure(_("Expected one stable spotify-client package for amd64."))
    row = matches[0]
    try:
        version = row["Version"].removeprefix("1:")
        pkg = Package(
            version, int(row["Size"]), row["SHA256"], row["Depends"], row["Recommends"]
        )
    except (KeyError, ValueError) as exc:
        raise Failure(_("Incomplete package metadata: {error}").format(error=exc)) from exc
    if not (
        row["Version"] == "1:" + version
        and re.fullmatch(r"[0-9]+(?:\.[a-zA-Z0-9]+)+", version)
        and re.fullmatch("[0-9a-f]{64}", pkg.sha256)
        and row.get("Filename") == pkg.remote
        and 0 < pkg.size <= 1024**3
    ):
        raise Failure(_("Unexpected package version, path, size or digest."))
    return pkg


def verify_index(release: str, index: Path) -> Package:
    hashes = release.partition("\nSHA256:\n")[2].split("\nSHA", 1)[0]
    expected = f"{digest(index)} {index.stat().st_size} {INDEX}"
    if expected not in (line.strip() for line in hashes.splitlines()):
        raise Failure(_("Packages does not match the signed index. Retry the update."))
    return parse_index(index.read_text(encoding="utf-8"))


def progress(count: int, total: int, elapsed: float, offset: int) -> None:
    speed = (count - offset) / max(elapsed, 0.001)
    remaining = (total - count) / speed
    print(
        f"\r  {count / total:6.1%}  {count / 2**20:.1f}/{total / 2**20:.1f} MiB"
        f"  {speed / 2**20:.1f} MiB/s  ETA {remaining:4.0f}s   ",
        end="",
        flush=True,
        file=sys.stderr,
    )


def fetch(remote: str, target: Path, size: int = 0) -> None:
    for attempt in range(1, 4):
        try:
            transfer(remote, target, size)
            return
        except (
            ConnectionError,
            TimeoutError,
            socket.gaierror,
            http.client.IncompleteRead,
        ) as exc:
            if attempt == 3:
                raise Failure(
                    _("Check your connection to {host}: {error}").format(host=HOST, error=exc)
                ) from exc
            LOG.warning(_("Retrying %s (%d/3): %s"), target.name, attempt + 1, exc)
            time.sleep(attempt)
        except (OSError, http.client.HTTPException) as exc:
            raise Failure(
                _("Download failed; check connectivity and disk space: {error}").format(
                    error=exc
                )
            ) from exc


def response_offset(response: http.client.HTTPResponse, offset: int, size: int) -> int:
    if response.status == 200:
        return 0
    if response.status in (408, 429, 500, 502, 503, 504):
        raise ConnectionError(f"HTTP {response.status} {response.reason}")
    expected = f"bytes {offset}-{size - 1}/{size}"
    if response.status == 206 and offset and response.getheader("Content-Range") == expected:
        return offset
    raise Failure(
        _("Unexpected HTTP response: {status} ({range})").format(
            status=response.status, range=response.getheader("Content-Range", "-")
        )
    )


def transfer(remote: str, target: Path, size: int) -> None:
    LOG.debug("https://%s/%s", HOST, remote)
    conn = http.client.HTTPSConnection(HOST, timeout=120 if size else 30)
    display = bool(size and sys.stderr.isatty())
    try:
        position = target.stat().st_size if size and target.is_file() else 0
        offset = position if position < size else 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        if offset:
            LOG.info(_("Resuming at %.1f MiB"), offset / 2**20)
        conn.request("GET", "/" + remote, headers=headers)
        response = conn.getresponse()
        if offset and response.status == 416:
            target.unlink()
            raise ConnectionError("HTTP 416")
        offset = response_offset(response, offset, size)
        count = offset
        start = time.monotonic()
        with target.open("ab" if offset else "wb") as stream:
            while chunk := response.read(64 * 1024):
                count += len(chunk)
                if count > (size or 8 * 1024**2):
                    raise Failure(
                        _("Download exceeds the expected size: {file}").format(file=target.name)
                    )
                stream.write(chunk)
                if display:
                    progress(count, size, time.monotonic() - start, offset)
        if size and count < size:
            raise http.client.IncompleteRead(b"", size - count)
    finally:
        conn.close()
        if display:
            print(file=sys.stderr)


def update(*, offline: bool) -> Package:
    CACHE.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=CACHE) as tmp:
        folder = CACHE if offline else Path(tmp)
        signed = folder / "InRelease"
        index = folder / "Packages"
        if not offline:
            fetch("dists/stable/InRelease", signed)
        elif not (signed.is_file() and index.is_file()):
            raise Failure(_("No signed cache. Run download without --offline first."))
        plaintext = Path(tmp) / "Release"
        status = run(
            "gpgv",
            "--keyring",
            str(KEY),
            "--status-fd",
            "1",
            "--output",
            str(plaintext),
            str(signed),
        )
        if f"[GNUPG:] VALIDSIG {FINGERPRINT} " not in status:
            raise Failure(_("Unexpected Spotify signing key. Check the upstream fingerprint."))
        release = plaintext.read_text(encoding="utf-8")
        if not offline:
            fetch("dists/stable/" + INDEX, index)
        pkg = verify_index(release, index)
        if not offline:
            index.replace(CACHE / index.name)
            signed.replace(CACHE / signed.name)
    return pkg


def valid(path: Path, pkg: Package) -> bool:
    return path.is_file() and path.stat().st_size == pkg.size and digest(path) == pkg.sha256


def download(pkg: Package, *, offline: bool) -> None:
    if valid(pkg.local, pkg):
        LOG.info(_("Verified cache: %s"), pkg.filename)
        return
    if offline:
        raise Failure(_("Cached DEB missing or corrupt. Run download without --offline."))
    LOG.info(_("Downloading %s"), pkg.filename)
    path = CACHE / f"{pkg.sha256}.part"
    if not valid(path, pkg):
        fetch(pkg.remote, path, pkg.size)
    if not valid(path, pkg):
        path.unlink(missing_ok=True)
        raise Failure(_("DEB size or SHA256 mismatch. File discarded; retry download."))
    path.replace(pkg.local)
