"""Retrieve one explicitly authorized W17 APK and verify its pinned identity."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen
from zipfile import ZipFile

DRIVE = "https://www.googleapis.com/drive/v3/files"
NAME = "Apple Music TV.8.17 Emulator-Test.apk"
SIZE = 94_949_864
SHA256 = "1d847db46ee8268d7a9efb1990ff27b70c0ae09279f8e6697b34ab80655b9644"
CERT = "75e7f7ec88f61c0b35114ec6c63f1c45d20fb7ca733c4a6abb481ad7d72d6ff7"


def require(condition):
    if not condition:
        raise ValueError("verification failed")


def fetch(path):
    token = os.environ["DRIVE_TOKEN"]
    def open_drive(url):
        request = Request(url)
        request.add_unredirected_header("Authorization", "Bearer " + token)
        return urlopen(request, timeout=60)

    query = urlencode({
        "q": f"trashed = false and name = '{NAME}'",
        "fields": "nextPageToken,files(id,size,sha256Checksum)",
        "pageSize": 100,
        "spaces": "drive",
    })
    with open_drive(DRIVE + "?" + query) as response:
        data = json.loads(response.read(65536))
    require(not data.get("nextPageToken"))
    matches = [item for item in data.get("files", []) if item.get("size") == str(SIZE)]
    require(len(matches) == 1)
    item = matches[0]
    require(item.get("sha256Checksum", SHA256) == SHA256)
    print("PASS unique W17 Drive metadata", flush=True)
    identifier = item["id"]
    require(re.fullmatch(r"[\w-]+", identifier, re.ASCII))
    media = DRIVE + "/" + quote(identifier, safe="") + "?alt=media"
    size = 0
    digest = hashlib.sha256()
    with open_drive(media) as response, path.open("xb") as output:
        while chunk := response.read(1 << 20):
            size += len(chunk)
            require(size <= SIZE)
            digest.update(chunk)
            output.write(chunk)
    require(size == SIZE and digest.hexdigest() == SHA256)


def verify(path, sdk):
    require(path.stat().st_size == SIZE)
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == SHA256)
    print("PASS W17 byte size and SHA-256", flush=True)
    build_tools = sdk / "build-tools" / "35.0.0"

    def output(argv):
        return subprocess.run(argv, capture_output=True, text=True, check=True, timeout=120).stdout

    sign = output([build_tools / "apksigner", "verify", "--verbose", "--print-certs", path])
    certs = re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([a-f0-9]{64})$", sign, re.M)
    require(certs == [CERT] and re.search(r"^Verified using v3 scheme [^\n]*: true$", sign, re.M))
    print("PASS W17 v3 signature and certificate", flush=True)
    badging = output([build_tools / "aapt", "dump", "badging", path])
    require(re.search(r"^package: name='com\.apple\.android\.music' versionCode='1614' versionName='7\.0\.0'", badging, re.M))
    require(re.search(r"^leanback-launchable-activity: name='[\w.$]+'", badging, re.M))
    with ZipFile(path) as apk:
        libraries = [name for name in apk.namelist() if name.startswith("lib/") and name.endswith(".so")]
        require(len(libraries) == len(set(libraries)) == 25)
        for name in libraries:
            require(re.fullmatch(r"lib/armeabi-v7a/[^/]+\.so", name))
            with apk.open(name) as library:
                elf = library.read(20)
            require(elf[:6] == b"\x7fELF\x01\x01" and elf[18:20] == b"\x28\x00")
    print("PASS W17 package, version 7.0.0/1614, Leanback declaration and 25 ARMv7 libraries", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["fetch", "verify"])
    parser.add_argument("apk", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == "fetch":
            fetch(args.apk)
            print("PASS authenticated W17 download")
        else:
            verify(args.apk, Path(os.environ["ANDROID_HOME"]))
    except HTTPError as error:
        print(f"FAIL W17 fixture {args.action} HTTP {int(error.code)}", file=sys.stderr)
        return 1
    except Exception:
        print(f"FAIL W17 fixture {args.action}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
