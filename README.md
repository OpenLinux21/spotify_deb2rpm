# spotify_deb2rpm

[简体中文](README.zh-CN.md)

Build a local **Fedora 45 x86_64** RPM from the official Spotify stable Debian package. Python 3.12+ standard library at runtime. No pip, container or APT setup needed.

## Quick start

```bash
sudo dnf install git python3 rpm-build redhat-rpm-config binutils coreutils \
  diffutils desktop-file-utils gnupg2 tar gzip
git clone https://github.com/OpenLinux21/spotify_deb2rpm.git
cd spotify_deb2rpm
python3 build.py
```

Run the build as a regular user with at least 2 GiB free. It prints the RPM path and simulates a DNF transaction. Review the result, then optionally install:

```bash
python3 build.py install
```

Only `install` invokes `sudo dnf install`. DNF asks for confirmation. If migrating from an `alien` package whose uninstall scripts delete desktop icons, remove it separately before installing the new RPM.

## Commands

Use `python3 build.py [command] [options]`. English is the default; `--lang zh_CN` selects Simplified Chinese. Use `--verbose` for external commands, ELF requirements and DNF output.

| Command | Action |
|---|---|
| `check` | Check the host, required tools and RPM distribution macro. |
| `update` | Fetch the signed stable index and print the available version. |
| `download` | Also download and verify the amd64 DEB, reusing a matching cache. |
| `inspect` | Also compare control metadata, inspect ELF libraries and check compatibility. |
| `build` (default) | Run the pipeline, build RPM and SRPM, verify and simulate installation. |
| `verify` | Recheck the most recent local build and simulate installation. |
| `install` | Verify and install the most recent build. |
| `clean` | Delete `build/` including its logs. Keep `cache/` and `dist/`. |

Downloads retry transient network failures and resume from `cache/<sha256>.part` on the next run. Only a complete, verified DEB enters the package cache.

`python3 build.py --offline` revalidates the cached signed index and DEB and skips DNF simulation. Populate the cache first with `python3 build.py download`. Offline installation is not supported.

## Output and trust

Each successful build writes `dist/<version>/` with the RPM, SRPM, rendered SPEC, `manifest.json` and `SHA256SUMS`. The build log is `build/rpmbuild.log`. Rebuilding a version replaces its outputs. `verify` checks local integrity, not a publisher signature: these locally built RPMs are unsigned.

The builder authenticates `InRelease` using `gpgv` with the [official Spotify key](https://download.spotify.com/debian/pubkey_5384CE82BA52C83A.asc) in `keys/spotify.gpg` (fingerprint `E1096BCBFF6D418796DE78515384CE82BA52C83A`). It checks the signed index hash, then the DEB size and SHA256. A key rotation, new dependency set or incompatible archive layout requires review. Do not bypass these checks.

RPM generates ELF requirements. Private libraries stay under `/usr/lib64/spotify`; the desktop entry, `spotify:` handler and icons are RPM-owned. The SPEC compares the packaged executables and libraries with the originals. Debian maintainer scripts are not executed. Matching FFmpeg ABI 61, 60 or 58 pairs are weak dependencies; an enabled RPM Fusion Free repository can provide `compat-ffmpeg4`. Successful packaging does not test playback or GPU stability.

## Development

Install `gettext` for translation edits and `python3.12` for the development environment. The two Python development tools are pinned in `requirements-dev.txt`.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
ruff check .
ruff format --check .
basedpyright
python -m unittest discover
```

After editing translations, regenerate the bundled catalog before testing:

```bash
cd locale/zh_CN/LC_MESSAGES
msgfmt --check-format -o spotify.mo spotify.po
```

Tests run without network access and require `gpgv` and `rpmspec`. The [MIT license](LICENSE) covers the project code. Spotify is proprietary; the SRPM contains the upstream binary DEB, not client source code. See [Spotify's terms](https://www.spotify.com/legal/end-user-agreement/).
