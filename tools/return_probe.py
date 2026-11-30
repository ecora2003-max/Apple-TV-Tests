"""Verify the private disposable return slot using exclusively fixed synthetic bytes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
NAME = "W17 visual private return probe (synthetic).txt"
START_SIZE = 29
START_HASH = "4ac65f21ca7585c5160da4d9756e8b3adb2671909f0d3d07842a752b891e8de1"
PAYLOAD = b"W17 synthetic private return verified.\n"
END_HASH = hashlib.sha256(PAYLOAD).hexdigest()


def require(condition):
    if not condition:
        raise ValueError("slot verification failed")


def request(url, *, data=None, etag=None):
    req = Request(url, data=data, method="PATCH" if data is not None else "GET")
    req.add_unredirected_header("Authorization", "Bearer " + os.environ["DRIVE_TOKEN"])
    if data is not None:
        req.add_header("Content-Type", "text/plain")
        if etag:
            req.add_header("If-Match", etag)
    return urlopen(req, timeout=30)


def select(locator):
    query = urlencode({
        "q": f"trashed = false and name = '{NAME}'",
        "fields": "nextPageToken,files(id,size,sha256Checksum,capabilities(canEdit),mimeType)",
        "spaces": "drive", "pageSize": 100,
    })
    with request(API + "?" + query) as resp:
        data = json.loads(resp.read(65536))
    items = data.get("files", [])
    require(not data.get("nextPageToken") and len(items) == 1)
    item = items[0]
    require(item.get("size") == str(START_SIZE) and item.get("sha256Checksum") == START_HASH and
            item.get("capabilities", {}).get("canEdit") is True and item.get("mimeType") == "text/plain")
    identifier = item["id"]
    require(re.fullmatch(r"[A-Za-z0-9_-]+", identifier))
    with locator.open("x") as out:
        out.write(identifier)
    print("PASS unique synthetic slot has pinned original metadata")


def patch(locator):
    identifier = locator.read_text()
    require(re.fullmatch(r"[A-Za-z0-9_-]+", identifier))
    suffix = "/" + quote(identifier, safe="")
    url = API + suffix + "?alt=media"
    with request(url) as resp:
        preimage = resp.read(START_SIZE + 1)
        etag = resp.headers.get("ETag")
    require(len(preimage) == START_SIZE and hashlib.sha256(preimage).hexdigest() == START_HASH)
    print("PASS drive.file sees exact synthetic preimage", flush=True)
    fields = urlencode({"uploadType": "media", "fields": "size,sha256Checksum"})
    with request(UPLOAD + suffix + "?" + fields, data=PAYLOAD, etag=etag) as resp:
        written = json.loads(resp.read(2048))
    require(written.get("size") == str(len(PAYLOAD)) and written.get("sha256Checksum") == END_HASH)
    with request(url) as resp:
        require(resp.read(len(PAYLOAD) + 1) == PAYLOAD)
    print(f"PASS synthetic return media, size={len(PAYLOAD)} sha256={END_HASH}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["select", "patch"])
    parser.add_argument("locator", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == "select":
            select(args.locator)
        else:
            patch(args.locator)
    except HTTPError as error:
        print(f"INCOMPLETE synthetic {args.action} HTTP {int(error.code)}", file=sys.stderr)
        return 1
    except Exception:
        print(f"INCOMPLETE synthetic {args.action} invariant", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
