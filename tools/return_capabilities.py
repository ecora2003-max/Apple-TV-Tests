"""Probe existing return capabilities with fixed synthetic content only."""

import hashlib
import json
import os
import re
import sys
from collections import Counter
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

DRIVE = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
DRIVES = "https://www.googleapis.com/drive/v3/drives"
STORAGE = "https://storage.googleapis.com/storage/v1/b"
PAYLOAD = b"Apple TV private return capability probe. Synthetic bytes only.\n"
NAME = "Apple TV synthetic capability probe.txt"
BOUNDARY = "apple-tv-synthetic-capabilities-v1"
KNOWN_REASONS = {
    "accessNotConfigured", "forbidden", "insufficientPermissions", "notFound",
    "storageQuotaExceeded", "PERMISSION_DENIED", "SERVICE_DISABLED",
}
FILE_CAPABILITIES = (
    "canEdit", "canModifyContent", "canRename", "canShare", "canAddChildren", "canTrash", "canDelete",
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


def request(url, *, method="GET", body=None, content_type=None):
    req = Request(url, data=body, method=method)
    req.add_unredirected_header("Authorization", "Bearer " + os.environ["PROBE_TOKEN"])
    if content_type:
        req.add_header("Content-Type", content_type)
    with build_opener(NoRedirect).open(req, timeout=15) as response:
        result = response.read(65537)
    if len(result) > 65536:
        raise ValueError("oversized response")
    return result


def drive_probe():
    identifiers = json.loads(request(DRIVE + "/generateIds?count=1"))["ids"]
    if len(identifiers) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]+", identifiers[0]):
        raise ValueError("invalid allocated identifier")
    identifier = identifiers[0]
    metadata = json.dumps({"id": identifier, "name": NAME, "mimeType": "text/plain"}).encode()
    separator = ("--" + BOUNDARY + "\r\n").encode()
    body = (separator + b"Content-Type: application/json; charset=UTF-8\r\n\r\n" + metadata
            + b"\r\n" + separator + b"Content-Type: text/plain\r\n\r\n" + PAYLOAD
            + ("\r\n--" + BOUNDARY + "--\r\n").encode())
    query = urlencode({"uploadType": "multipart", "fields": "id,size,sha256Checksum,shared"})
    uri = DRIVE + "/" + identifier
    try:
        try:
            created = json.loads(request(DRIVE_UPLOAD + "?" + query, method="POST", body=body,
                                         content_type="multipart/related; boundary=" + BOUNDARY))
        except HTTPError as error:
            report_denial("drive.file create", error)
            return
        if (created.get("id") != identifier or created.get("shared") is not False
                or created.get("size") != str(len(PAYLOAD))
                or created.get("sha256Checksum") != hashlib.sha256(PAYLOAD).hexdigest()
                or request(uri + "?alt=media") != PAYLOAD):
            raise ValueError("synthetic file identity or byte check failed")
        print(f"PASS drive.file create and private service-account readback, size={len(PAYLOAD)}")
    finally:
        # The API-issued ID is unique to this synthetic request and is never logged.
        try:
            request(uri, method="DELETE")
        except HTTPError as error:
            if error.code != 404:
                raise


def storage_probe():
    query = urlencode({"project": "apple-tv-testing", "maxResults": 100,
                       "fields": "nextPageToken,items(iamConfiguration(publicAccessPrevention))"})
    try:
        listing = json.loads(request(STORAGE + "?" + query))
    except HTTPError as error:
        report_denial("Cloud Storage bucket discovery", error)
        return
    items = listing.get("items", [])
    enforced = sum(item.get("iamConfiguration", {}).get("publicAccessPrevention") == "enforced"
                   for item in items)
    print(f"PASS Cloud Storage bucket discovery, bucket_count={len(items)} "
          f"public_access_prevention_enforced={enforced} more={int(bool(listing.get('nextPageToken')))}")


def list_pages(url, result_key, params):
    query = dict(params, pageSize=100)
    seen = set()
    for _ in range(20):
        page = json.loads(request(url + "?" + urlencode(query)))
        if page.get("incompleteSearch", False):
            raise ValueError("incomplete provider listing")
        yield from page.get(result_key, [])
        token = page.get("nextPageToken")
        if not token:
            return
        if token in seen:
            raise ValueError("repeated page token")
        seen.add(token)
        query["pageToken"] = token
    raise ValueError("inventory exceeded page budget")


def drive_inventory():
    counts = Counter()
    file_fields = "driveId,ownedByMe,capabilities(" + ",".join(FILE_CAPABILITIES) + ")"
    for entry in list_pages(DRIVE, "files", {
        "corpora": "allDrives", "includeItemsFromAllDrives": "true", "supportsAllDrives": "true",
        "spaces": "drive", "q": "trashed = false",
        "fields": f"nextPageToken,incompleteSearch,files({file_fields})",
    }):
        counts["files"] += 1
        counts["owned"] += entry.get("ownedByMe") is True
        counts["shared_drive_files"] += bool(entry.get("driveId"))
        capabilities = entry.get("capabilities", {})
        for capability in FILE_CAPABILITIES:
            counts[capability] += capabilities.get(capability) is True
            counts["unreported"] += type(capabilities.get(capability)) is not bool

    for drive in list_pages(DRIVES, "drives", {
        "fields": "nextPageToken,drives(capabilities(canAddChildren,canManageMembers,canShare))",
    }):
        counts["shared_drives"] += 1
        capabilities = drive.get("capabilities", {})
        for capability in ("canAddChildren", "canManageMembers", "canShare"):
            counts["drive_" + capability] += capabilities.get(capability) is True
            counts["unreported"] += type(capabilities.get(capability)) is not bool

    keys = ("files", "owned", "shared_drive_files", *FILE_CAPABILITIES, "shared_drives",
            "drive_canAddChildren", "drive_canManageMembers", "drive_canShare", "unreported")
    print("PASS read-only Drive capabilities " + " ".join(f"{key}={counts[key]}" for key in keys))


def report_denial(operation, error):
    try:
        detail = json.loads(error.read(65536))["error"]
        values = [item.get("reason") for item in detail.get("errors", [])]
        values += [item.get("reason") for item in detail.get("details", [])]
        values.append(detail.get("status"))
        reason = next((value for value in values if value in KNOWN_REASONS), "other")
    except (ValueError, KeyError, TypeError):
        reason = "other"
    print(f"BLOCKED {operation} HTTP {int(error.code)} reason={reason}")


if __name__ == "__main__":
    try:
        {"drive": drive_probe, "storage": storage_probe, "drive-inventory": drive_inventory}[sys.argv[1]]()
    except HTTPError as error:
        report_denial("synthetic probe", error)
        sys.exit(1)
    except Exception:
        print("INCOMPLETE synthetic capability probe invariant", file=sys.stderr)
        sys.exit(1)
