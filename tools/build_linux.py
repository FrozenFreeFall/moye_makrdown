"""Build a self-contained Linux x86-64 archive on Windows or Linux."""
import hashlib
import io
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "linux"
OUTPUT = ROOT / "dist" / "Markleaf-Linux-x64.tar.gz"
# Astral python-build-standalone, install_only_stripped build for glibc.
RUNTIME = "cpython-3.12.16%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
URL = f"https://github.com/astral-sh/python-build-standalone/releases/download/20261215/{RUNTIME}"
SHA256 = "482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad"
SITE = "Markleaf/python/lib/python3.12/site-packages"
LAUNCHER = b'''#!/bin/sh
set -eu
root=$(dirname "$(readlink -f -- "$0")")
exec "$root/python/bin/python3.12" -E -s -B -X utf8 "$root/app/main.py" "$@"
'''


def runtime():
    path = BUILD / RUNTIME
    if path.exists():
        data = path.read_bytes()
    else:
        print("Downloading Linux CPython...", flush=True)
        with urlopen(URL, timeout=90) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError(f"Invalid CPython checksum. Remove {path} if present and rebuild.")
    if not path.exists():
        path.write_bytes(data)
    return path


def download_wheels(directory):
    # pip does not expand newer manylinux tags to earlier glibc versions.
    platforms = [f"manylinux_2_{v}_x86_64" for v in range(34, 16, -1)]
    platforms.append("manylinux2014_x86_64")
    subprocess.run([
        sys.executable, "-m", "pip", "download", "--only-binary=:all:",
        "--implementation=cp", "--python-version=3.12", "--abi=cp312",
        *(f"--platform={tag}" for tag in platforms),
        "-r", str(ROOT / "requirements.txt"), "-d", str(directory),
    ], check=True)


def add_file(bundle, name, data, mode=0o644):
    member = tarfile.TarInfo(f"Markleaf/{name}")
    member.mode, member.size = mode, len(data)
    bundle.addfile(member, io.BytesIO(data))


def assemble(output, python, wheels):
    # Stream both archive formats so a Windows checkout preserves Unix links,
    # executable bits and case-sensitive paths without installing foreign code.
    with tarfile.open(output, "w:gz", compresslevel=6) as bundle:
        add_file(bundle, "Markleaf", LAUNCHER, 0o755)
        add_file(bundle, "LICENSE", (ROOT / "LICENSE").read_bytes())
        add_file(bundle, "README.md", (ROOT / "docs" / "Linux.md").read_bytes())
        for path in sorted(ROOT.glob("*.py")):
            add_file(bundle, f"app/{path.name}", path.read_bytes())
        with tarfile.open(python, "r:gz") as archive:
            for member in archive:
                if member.name.startswith(("python/bin/pip", "python/lib/python3.12/site-packages/pip")):
                    continue
                data = archive.extractfile(member) if member.isfile() else None
                member.name = "Markleaf/" + member.name
                if member.isfile():
                    member.mode &= ~0o022
                bundle.addfile(member, data)
        for path in sorted(wheels.glob("*.whl")):
            with ZipFile(path) as wheel:
                for entry in wheel.infolist():
                    if entry.is_dir():
                        continue
                    # Our dependencies install entirely into site-packages.
                    if ".data/" in entry.filename:
                        raise ValueError(f"Wheel needs additional installation steps: {path.name}")
                    member = tarfile.TarInfo(f"{SITE}/{entry.filename}")
                    member.size = entry.file_size
                    member.mode = 0o755 if entry.external_attr >> 16 & 0o111 else 0o644
                    with wheel.open(entry) as source:
                        bundle.addfile(member, source)


def main():
    if sys.version_info < (3, 12):
        raise SystemExit("Use Python 3.12 or newer to resolve the Mermaid dependency.")
    BUILD.mkdir(parents=True, exist_ok=True)
    OUTPUT.parent.mkdir(exist_ok=True)
    python = runtime()
    with TemporaryDirectory(dir=BUILD) as tmp:
        stage = Path(tmp)
        download_wheels(stage)
        archive = stage / OUTPUT.name
        assemble(archive, python, stage)
        if sys.platform == "linux" and platform.machine() == "x86_64":
            with tarfile.open(archive) as bundle:
                bundle.extractall(stage, filter="data")
            subprocess.run([stage / "Markleaf/Markleaf", "--self-test"], check=True,
                           env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        else:
            print("Run QT_QPA_PLATFORM=offscreen ./Markleaf/Markleaf --self-test on Linux.")
        archive.replace(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    main()
