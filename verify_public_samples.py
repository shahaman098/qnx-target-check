#!/usr/bin/env python3
"""Verify the host inspector using published QNX and Debian curl builds."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from subprocess import check_output
from tarfile import open as tar_open
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from target_check import check_stage, inspect


QNX_URL = "https://curl.se/qnx/dl/curl-8.23.0-1-qnxsdp8.0.tar.gz"
QNX_SHA256 = "88b32134ab0118d2473390117cca4f214297ecc3ef34bb80595779d3075a2ffa"
LINUX_URL = "https://deb.debian.org/debian/pool/main/c/curl/curl_7.88.1-10+deb12u15_arm64.deb"
LINUX_SHA256 = "880d20cb636d2c36b2f57c58ab284b442a1680365b488d3e696c147c4d84ef25"
IMPORTS = ["libcurl.so.12", "libssl.so.3", "libcrypto.so.3", "libz.so.2", "libsocket.so.4", "libc.so.6"]


def download(url, checksum):
    with urlopen(url, timeout=30) as response:
        content = response.read(12 * 1024 * 1024 + 1)
    if sha256(content).hexdigest() != checksum:
        raise ValueError(f"source content does not match its pinned SHA-256: {url}")
    return content


def copy_member(archive, name, output):
    entry = archive.getmember(name)
    if not entry.isfile():
        raise ValueError(f"expected a regular archive member: {name}")
    with archive.extractfile(entry) as source:
        output.write_bytes(source.read())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(root):
    with tar_open(fileobj=BytesIO(download(QNX_URL, QNX_SHA256)), mode="r:gz") as qnx:
        for target, package_arch in (("aarch64", "aarch64le"), ("x86_64", "x86_64")):
            stage = root / f"stage-{target}"
            stage_dir = stage / "usr/lib/wolfssl"
            stage_dir.mkdir(parents=True)
            binary = root / f"curl-{target}"
            package_root = f"target/qnx/{package_arch}/usr"
            copy_member(qnx, f"{package_root}/bin/wolfssl/curl", binary)
            copy_member(qnx, f"{package_root}/lib/wolfssl/libcurl.so.12", stage_dir / "libcurl.so.12")
            report = inspect(binary, target, include_dependencies=True)
            require(report["ok"], f"QNX curl {target} was rejected")
            require(report["dynamic"]["needed"] == IMPORTS, f"unexpected imports for QNX curl {target}")
            require(len(report["dynamic"]["rpath"]) == 1, f"expected a recorded RPATH for QNX curl {target}")
            print(f"QNX 8.0 {target}: loader and six direct imports verified")

            check_stage(report, stage, ["/usr/lib/wolfssl"], transitive=True)
            states = [item["status"] for item in report["stage"]["direct_dependencies"]]
            require(states == ["present"] + ["missing"] * 5 and not report["ok"], f"wrong stage verdict for {target}")
            require(report["stage"]["shared_objects"] == [{
                "path": "/usr/lib/wolfssl/libcurl.so.12",
                "dependencies": [{"name": name, "status": "missing"} for name in IMPORTS[1:]],
                "ok": False,
            }], f"unexpected libcurl dependency graph for {target}")
            print(f"Partial {target} stage: libcurl present, with five missing imports of its own")

    package = root / "curl-debian.deb"
    package.write_bytes(download(LINUX_URL, LINUX_SHA256))
    data_tar = check_output(["ar", "p", str(package), "data.tar.xz"], timeout=20)
    linux_binary = root / "curl-debian"
    with tar_open(fileobj=BytesIO(data_tar), mode="r:xz") as archive:
        copy_member(archive, "./usr/bin/curl", linux_binary)
    report = inspect(linux_binary, "aarch64", include_dependencies=True)
    require(report["machine_matches"] and not report["ok"], "Linux AArch64 curl was accepted as QNX")
    require(report["interpreter"] == "/lib/ld-linux-aarch64.so.1", "unexpected Linux interpreter")
    print("Debian AArch64: architecture matched and Linux loader was rejected")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", type=Path, help="new directory to keep the extracted samples in")
    args = parser.parse_args()
    if args.keep:
        args.keep.mkdir(parents=True, exist_ok=False)
        verify(args.keep)
    else:
        with TemporaryDirectory(prefix="qnx-public-check-") as folder:
            verify(Path(folder))
