"""Retrieve one explicitly authorized signed APK and verify its pinned identity."""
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

from fixtures import transfer_fixture

DRIVE = "https://www.googleapis.com/drive/v3/files"
PIN = transfer_fixture()
CERT = "75e7f7ec88f61c0b35114ec6c63f1c45d20fb7ca733c4a6abb481ad7d72d6ff7"


def require(condition):
    if not condition:
        raise ValueError("verification failed")


def fetch(path):
    token = os.environ["DRIVE_TOKEN"]
    require(bool(PIN.name))

    def open_drive(url):
        request = Request(url)
        request.add_unredirected_header("Authorization", "Bearer " + token)
        return urlopen(request, timeout=60)

    query = urlencode({
        "q": f"trashed = false and name = '{PIN.name}'",
        "fields": "nextPageToken,files(id,size,sha256Checksum)",
        "pageSize": 100,
        "spaces": "drive",
    })
    with open_drive(DRIVE + "?" + query) as response:
        data = json.loads(response.read(65536))
    require(not data.get("nextPageToken"))
    matches = [item for item in data.get("files", []) if item.get("size") == str(PIN.size)]
    require(len(matches) == 1)
    item = matches[0]
    require(item.get("sha256Checksum", PIN.sha256) == PIN.sha256)
    print(f"PASS unique {PIN.label} Drive metadata", flush=True)
    identifier = item["id"]
    require(re.fullmatch(r"[\w-]+", identifier, re.ASCII))
    media = DRIVE + "/" + quote(identifier, safe="") + "?alt=media"
    size = 0
    digest = hashlib.sha256()
    with open_drive(media) as response, path.open("xb") as output:
        while chunk := response.read(1 << 20):
            size += len(chunk)
            require(size <= PIN.size)
            digest.update(chunk)
            output.write(chunk)
    require(size == PIN.size and digest.hexdigest() == PIN.sha256)


def verify(path, sdk):
    require(path.stat().st_size == PIN.size)
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == PIN.sha256)
    print(f"PASS {PIN.label} byte size and SHA-256", flush=True)
    build_tools = sdk / "build-tools" / "35.0.0"

    def output(argv):
        return subprocess.run(argv, capture_output=True, text=True, check=True, timeout=120).stdout

    sign = output([build_tools / "apksigner", "verify", "--verbose", "--print-certs", path])
    certs = re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([a-f0-9]{64})$", sign, re.M)
    require(certs == [CERT] and re.search(r"^Verified using v3 scheme [^\n]*: true$", sign, re.M))
    print(f"PASS {PIN.label} v3 signature and certificate", flush=True)
    badging = output([build_tools / "aapt", "dump", "badging", path])
    expected = f"package: name='com.apple.android.music' versionCode='{PIN.version_code}' versionName='{PIN.version_name}'"
    require(any(line.startswith(expected) for line in badging.splitlines()))
    require(re.search(r"^leanback-launchable-activity: name='[\w.$]+'", badging, re.M))
    manifest = output([build_tools / "aapt", "dump", "xmltree", path, "AndroidManifest.xml"])
    require(re.search(r'android:sharedUserId\(0x0101000b\)="com\.apple\.android"', manifest))
    with ZipFile(path) as apk:
        libraries = [name for name in apk.namelist() if name.startswith("lib/") and name.endswith(".so")]
        require(len(libraries) == len(set(libraries)) == 25)
        for name in libraries:
            require(re.fullmatch(r"lib/armeabi-v7a/[^/]+\.so", name))
            with apk.open(name) as library:
                elf = library.read(20)
            require(elf[:6] == b"\x7fELF\x01\x01" and elf[18:20] == b"\x28\x00")
    print(f"PASS {PIN.label} package, version {PIN.version_name}/{PIN.version_code}, shared UID, Leanback and 25 ARMv7 libraries", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["fetch", "verify"])
    parser.add_argument("apk", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == "fetch":
            fetch(args.apk)
            print(f"PASS authenticated {PIN.label} download")
        else:
            verify(args.apk, Path(os.environ["ANDROID_HOME"]))
    except HTTPError as error:
        print(f"FAIL {PIN.label} fixture {args.action} HTTP {int(error.code)}", file=sys.stderr)
        return 1
    except Exception:
        print(f"FAIL {PIN.label} fixture {args.action}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
