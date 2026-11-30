"""Read fixed focus categories from one cold U23 process without interacting with the UI."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace

from fixtures import selected, U23_UPGRADE_FIXTURES

PACKAGE = "com.apple.android.music"
OBSERVER = "tv.applemusic.checks.focus/.FocusProbe"
FOREGROUND = re.compile(r"Window\{([0-9a-fA-F]+) (u\d+) (com\.apple\.android\.music/[\w.$]+)\}")
FOCUS_LINE = " | grep -E '^[[:space:]]*mCurrentFocus='"
PUBLIC_ROLES = ("unavailable", "tab-host", "nested-container", "nested-fragment",
                "child-of-tab-host", "child-of-nested-container", "child-of-nested-fragment",
                "wide-top", "other")


def require(value):
    if not value:
        raise ValueError("observation unavailable")


def parse_roles(raw):
    require(isinstance(raw, bytes) and len(raw) <= 256)
    rows = [line for line in raw.splitlines() if line]
    require(len(rows) == 3 and rows[-1] == b"INSTRUMENTATION_CODE: -1")
    result = {}
    for row in rows[:-1]:
        m = re.fullmatch(rb"INSTRUMENTATION_RESULT: (initial_origin|settled_origin)=([0-8])", row)
        require(m and m[1] not in result)
        result[m[1]] = PUBLIC_ROLES[int(m[2])]
    return result[b"initial_origin"], result[b"settled_origin"]


def foreground(tv):
    # Only filtered current-focus fields cross ADB. Never persist or print tokens.
    for suffix in (" displays", ""):
        data = tv.shell("dumpsys window" + suffix + FOCUS_LINE, timeout=8, check=False)
        if not data:
            continue
        matches = [re.fullmatch(r"\s*mCurrentFocus=(.+)", line) for line in data.splitlines()]
        if not all(matches):
            return None
        tokens = {m[1] for m in matches}
        if len(tokens) != 1:
            return None
        match = FOREGROUND.fullmatch(tokens.pop())
        return match.groups() if match else None
    return None


def process(tv):
    pid = tv.shell("pidof", PACKAGE, check=False)
    return pid if re.fullmatch(r"[1-9]\d*", pid) else None


def start_leanback(tv, component):
    result = tv.adb("shell", "am", "start", "-W", "-a", "android.intent.action.MAIN", "-c",
                    "android.intent.category.LEANBACK_LAUNCHER", "-n", component, timeout=55, check=False)
    require(not result.returncode and re.search(rb"(?m)^Status: ok\s*$", result.stdout)
            and PACKAGE.encode() in result.stdout)


def observe(tv, poll, component):
    start_leanback(tv, component)
    require(poll(10, lambda: process(tv) and foreground(tv)))
    tv.shell("am", "force-stop", PACKAGE)
    gone = tv.adb("shell", "pidof", PACKAGE, check=False)
    require(gone.returncode == 1 and not gone.stdout.strip() and not gone.stderr.strip())
    start_leanback(tv, component)
    pid = process(tv)
    require(pid)
    window = poll(5, lambda: foreground(tv))
    require(window and process(tv) == pid)
    response = tv.adb("shell", "am", "instrument", "-w", "-r", "-e", "focus_origin", "1", OBSERVER,
                      timeout=25, check=False)
    require(not response.returncode and not response.stderr.strip() and
            process(tv) == pid and foreground(tv) == window and process(tv) == pid)
    return parse_roles(response.stdout)


def run(harness, private, report, fixture):
    from runtime import SERIAL, has_kvm_vm
    from upgrade import input_component

    args = SimpleNamespace(avd="apple-tv-private", serial=SERIAL, boot_timeout=360, reuse_installed=True,
                           probe_apk=private / "arm-probe.apk", adb=harness.sdk_binary("platform-tools/adb", "adb"),
                           emulator=harness.sdk_binary("emulator/emulator", "emulator"),
                           aapt=harness.sdk_binary("build-tools/35.0.0/aapt", "aapt"))
    # Suppress emulator stdout and generic APK/JNI transcripts. This reader publishes only enums.
    out = private / "focus-origin"
    out.mkdir(mode=0o700)
    (out / "emulator.log").symlink_to(os.devnull)
    tv = harness.Tv(args, out, {})
    apk = private / "fixture.apk"
    component = input_component(harness, tv, apk, fixture)
    with harness.exclusive(SERIAL):
        try:
            report["stage"] = "boot"
            tv.start()
            require(tv.report["device"]["api"] == "34" and has_kvm_vm(tv.owned.pid))
            report["stage"] = "armv7"
            tv.run_probe()
            report["stage"] = "install"
            observer = tv.adb("install", "--no-streaming", str(private / "focus-probe.apk"),
                              timeout=65, check=False)
            require(not observer.returncode and observer.stdout.strip().splitlines()[-1:] == [b"Success"])
            tv.install(apk, PACKAGE)
            tv.installed_app = PACKAGE
            tv.require_installed_fixture(PACKAGE, fixture.sha256)
            report["stage"] = "focus"
            initial, settled = observe(tv, harness.poll, component)
        finally:
            tv.close()
    report.update(stage="complete", same_process_window=True, initial=initial, settled=settled)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("private_dir", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    report = dict(stage="fixture", initial="unavailable", settled="unavailable", same_process_window=False)
    try:
        require(os.environ.get("TV_MODE") == "focus-origin")
        fixture = selected()
        require(fixture == U23_UPGRADE_FIXTURES["upgrade"])
        source = args.checkout.resolve(strict=True)
        private = args.private_dir.resolve(strict=True)
        temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        require(private.is_relative_to(temp) and private != temp and not private.is_relative_to(source)
                and not private.is_relative_to(Path(__file__).resolve().parents[1]))
        commit = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True,
                                check=True, timeout=5).stdout.decode().strip()
        require(commit == fixture.source)
        sys.path.insert(0, str(source / "tools"))
        import test_android_tv as harness
        run(harness, private, report, fixture)
    except Exception:
        pass  # Device/transport errors can contain private data.
    print(json.dumps(report, sort_keys=True))
    return 0 if report["same_process_window"] and report["settled"] != "unavailable" else 1


if __name__ == "__main__":
    sys.exit(main())
