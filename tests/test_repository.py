import hashlib
import http.client
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from spotify_deb2rpm import repository
from spotify_deb2rpm.common import Failure, digest
from spotify_deb2rpm.repository import INDEX, download, parse_index, verify_index

PAYLOAD = b"demo"
RECORD = f"""Package: spotify-client
Architecture: amd64
Version: 1:1.2.3.ga0b
Size: 4
SHA256: {hashlib.sha256(PAYLOAD).hexdigest()}
Filename: pool/non-free/s/spotify-client/spotify-client_1.2.3.ga0b_amd64.deb
Depends: libc6
Recommends: libavcodec61
Description: music
 Package: continuation, not a second package
"""


class RepositoryTest(unittest.TestCase):
    def test_resume_only_appends_matching_ranges(self) -> None:
        for status, body, expected in (
            ("206 Partial Content\r\nContent-Range: bytes 2-3/4", b"mo", PAYLOAD),
            ("200 OK", PAYLOAD, PAYLOAD),
            ("206 Partial Content\r\nContent-Range: bytes 1-2/4", b"em", b"de"),
        ):
            reader, writer = socket.socketpair()
            with (
                self.subTest(status=status),
                reader,
                writer,
                tempfile.TemporaryDirectory() as tmp,
            ):
                target = Path(tmp) / "pkg.part"
                target.write_bytes(b"de")
                writer.sendall(f"HTTP/1.1 {status}\r\n\r\n".encode() + body)
                writer.shutdown(socket.SHUT_WR)
                response = http.client.HTTPResponse(reader)
                response.begin()
                with (
                    response,
                    patch.object(http.client.HTTPSConnection, "request"),
                    patch.object(
                        http.client.HTTPSConnection, "getresponse", return_value=response
                    ),
                ):
                    if expected == PAYLOAD:
                        repository.transfer("test", target, 4)
                    else:
                        with self.assertRaises(Failure):
                            repository.transfer("test", target, 4)
                self.assertEqual(target.read_bytes(), expected)

    def test_transient_timeout_retries_and_recovers(self) -> None:
        with (
            patch.object(repository, "transfer", side_effect=[TimeoutError(), None]),
            patch("time.sleep"),
            self.assertLogs("spotify", level="WARNING") as messages,
        ):
            repository.fetch("Packages", Path("test"))
        self.assertIn("2/3", messages.output[0])

    def test_selects_current_client(self) -> None:
        legacy = RECORD.replace("Package: spotify-client", "Package: spotify-client-qt")
        self.assertEqual(parse_index(legacy + "\n" + RECORD).version, "1.2.3.ga0b")

    def test_rejects_ambiguous_and_unsafe_records(self) -> None:
        for text in (
            RECORD + "\n" + RECORD,
            RECORD + "Size: 1",
            RECORD.replace("1.2.3.ga0b", "1.2.%{shell}"),
            RECORD.replace("pool/", "../"),
            RECORD.replace("amd64", "arm64"),
            RECORD.replace("Size: 4", "Size: -1"),
        ):
            with self.subTest(text=text), self.assertRaises(Failure):
                parse_index(text)

    def test_signed_digest_binds_exact_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Packages"
            size = path.write_bytes(RECORD.encode())
            signed = f"Suite: stable\nSHA256:\n {digest(path)} {size} {INDEX}\n"
            self.assertEqual(verify_index(signed, path), parse_index(RECORD))
            path.write_bytes(RECORD.replace("ga0b", "ga0c").encode())
            with self.assertRaises(Failure):
                verify_index(signed, path)

    def test_tampered_signed_metadata_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(repository, "CACHE", Path(tmp)):
            (Path(tmp) / "InRelease").write_text("unsigned", encoding="utf-8")
            (Path(tmp) / "Packages").write_text(RECORD, encoding="utf-8")
            with self.assertRaisesRegex(Failure, "gpgv"):
                repository.update(offline=True)

    def test_offline_cache_requires_full_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(repository, "CACHE", Path(tmp)):
            pkg = parse_index(RECORD)
            pkg.local.write_bytes(PAYLOAD)
            download(pkg, offline=True)
            pkg.local.write_bytes(b"fake")
            with self.assertRaises(Failure):
                download(pkg, offline=True)

    def test_bad_download_is_never_published(self) -> None:
        def corrupt(remote: str, target: Path, size: int) -> None:
            target.write_bytes(b"fake")

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(repository, "CACHE", Path(tmp)),
            patch.object(repository, "fetch", corrupt),
        ):
            pkg = parse_index(RECORD)
            with self.assertRaises(Failure):
                download(pkg, offline=False)
            self.assertFalse(pkg.local.exists())
