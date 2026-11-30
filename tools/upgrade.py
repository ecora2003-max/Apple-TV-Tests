"""Verify one pinned package replacement in a fresh, locked emulator."""

import argparse
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
from types import SimpleNamespace

from crash_summary import ENTRY, EVENT, PROCESS, app_kind
from fixtures import FIXTURES, U22_UPGRADE_FIXTURES, U23_UPGRADE_FIXTURES, UPGRADE_FIXTURES, u24_upgrade_pair
from runtime import SERIAL, has_kvm_vm
from w17_safe_visual import app_window

PACKAGE = "com.apple.android.music"
BASELINE = UPGRADE_FIXTURES["baseline"]
UPGRADE = UPGRADE_FIXTURES["upgrade"]
STAMP = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"


def require(check):
    if not check:
        raise ValueError("upgrade verification failed")


class StateReadError(ValueError):
    # Fixed diagnostic codes: 1 user/zone, 2 UID, 3 Packages, 4 target package,
    # 5 version, 6 last update, 7 installed user, 8 first install, 9 CE inode, 10 dates.
    def __init__(self, field):
        super().__init__("invalid package state")
        self.field = field


def state_check(condition, field):
    if not condition:
        raise StateReadError(field)


def one(pattern, data, field):
    matches = re.findall(pattern, data, re.M)
    state_check(len(matches) == 1, field)
    return matches[0]


@dataclass(frozen=True)
class State:
    user: str
    uid: str
    code: int
    first: datetime
    last: datetime
    inode: int | None
    timezone: str


def package_state(dump, listed, user, timezone):
    state_check(re.fullmatch(r"[0-9]+", user) and timezone, 1)
    uid = one(r"^package:" + re.escape(PACKAGE) + r" uid:(\d+)\s*$", listed, 2)
    # Scope to installed Packages (not a resolver/SharedUser/disabled-package dump).
    section = one(r"^Packages:[ \t]*\r?\n((?:^[ \t].*\r?\n|^\r?\n)+)", dump + "\n", 3)
    header = r"^(?P<indent>[ \t]+)Package \[" + re.escape(PACKAGE) + r"\] \([^\n]*\):[ \t]*$"
    headers = list(re.finditer(header, section, re.M))
    state_check(len(headers) == 1, 4)
    entry = headers[0]
    block = re.split(r"^" + re.escape(entry["indent"]) + r"Package \[", section[entry.end():],
                     maxsplit=1, flags=re.M)[0]
    code = int(one(r"^[ \t]+versionCode=(\d+)\b", block, 5))
    last = one(r"^[ \t]+lastUpdateTime=(" + STAMP + r")\s*$", block, 6)
    # On Android 14 firstInstallTime and CE inode are per-user. Ignore other users.
    head = list(re.finditer(r"^([ \t]+)User " + re.escape(user) + r": ([^\n]*)$", block, re.M))
    state_check(len(head) == 1 and re.search(r"\binstalled=true\b", head[0][2]), 7)
    user_block = re.split(r"(?m)^" + re.escape(head[0][1]) + r"\S", block[head[0].end():], maxsplit=1)[0]
    first = one(r"^[ \t]+firstInstallTime=(" + STAMP + r")\s*$", user_block, 8)
    inodes = re.findall(r"\bceDataInode=(\d+)\b", head[0][2])
    state_check(len(inodes) <= 1, 9)
    inode = int(inodes[0]) if inodes else 0
    fmt = "%Y-%m-%d %H:%M:%S"
    try:
        first_time, last_time = datetime.strptime(first, fmt), datetime.strptime(last, fmt)
    except ValueError as error:
        raise StateReadError(10) from error
    return State(user, uid, code, first_time, last_time, inode if inode > 0 else None, timezone)


def snapshot(tv, user):
    data = tv.shell("dumpsys", "package", PACKAGE, timeout=18)
    listed = tv.shell("cmd", "package", "list", "packages", "-U", "--user", user, PACKAGE)
    # Include effective zone and offset; the persistent ID may be empty on a fresh AVD.
    zone = (tv.shell("getprop", "persist.sys.timezone"), tv.shell("date", "+%Z"), tv.shell("date", "+%z"))
    state_check(zone[1] and re.fullmatch(r"[+-]\d{4}", zone[2]), 1)
    return package_state(data, listed, user, "|".join(zone))


def input_component(harness, tv, apk, expected):
    name, code = expected.version_name, expected.version_code
    require(harness.file_hash(apk) == expected.sha256 and harness.abi_set(apk) == {"armeabi-v7a"})
    data = harness.decoded(harness.command([tv.args.aapt, "dump", "badging", str(apk)]).stdout)
    require(re.search(r"^package: name='" + re.escape(PACKAGE) + "' versionCode='" + str(code)
                      + "' versionName='" + re.escape(name) + "'", data, re.M))
    return harness.leanback_component(data, PACKAGE)


def replacement(tv, path):
    # One replacement attempt. No retry, downgrade or recovery installation.
    response = tv.adb("install", "--no-streaming", "-r", str(path), timeout=150, check=False)
    (tv.out / "replacement.log").write_bytes(response.stdout + response.stderr)
    return response.returncode == 0 and response.stdout.strip().splitlines()[-1:] == [b"Success"]


def change_checks(before, after, baseline=BASELINE, upgrade=UPGRADE):
    inode_same = None
    if before.inode is not None and after.inode is not None:
        inode_same = before.inode == after.inode
    return {"same_android_user": before.user == after.user, "same_uid": before.uid == after.uid,
            "same_first_install_time": before.first == after.first, "same_timezone": before.timezone == after.timezone,
            "update_time_advanced": before.last < after.last, "ce_data_inode_same": inode_same,
            f"version_step_{baseline.version_code}_to_{upgrade.version_code}":
                (before.code, after.code) == (int(baseline.version_code), int(upgrade.version_code))}


def crash_window(text, start_ms):
    observed = crash = anr = False
    for row in text.splitlines():
        entry = ENTRY.match(row)
        if not entry:
            continue
        sec, frac, pid, _, tag, message = entry.groups()
        if int(sec) * 1000 + int(frac[:3].ljust(3, "0")) < start_ms:
            continue
        observed = True
        tag = tag.strip()
        if tag in {"am_crash", "am_anr"}:
            event = EVENT.match(message)
            if event and app_kind(event[2]):
                anr |= tag == "am_anr"
                crash |= tag == "am_crash"
        elif tag == "AndroidRuntime":
            match = PROCESS.match(message)
            if match and match[2] == pid and app_kind(match[1]):
                crash = True
        elif tag in {"DEBUG", "debuggerd"}:
            match = re.search(r">>> ([\w.:]+) <<<", message)
            if match and app_kind(match[1]):
                crash = True
    require(observed)
    return {"app_crash": crash, "app_anr": anr}


def launch(harness, tv, component, user, label, phase):
    try:
        tick = tv.shell("date", "+%s%N")
        require(re.fullmatch(r"\d{19}", tick))
        started_ms = int(tick) // 1_000_000
        response = tv.adb("shell", "am", "start", "-W", "--user", user, "-a", "android.intent.action.MAIN",
                          "-c", "android.intent.category.LEANBACK_LAUNCHER", "-n", shlex.quote(component),
                          timeout=50, check=False)
        output = response.stdout + response.stderr
        (tv.out / (label + "-launch.log")).write_bytes(output)
        phase["leanback"] = (response.returncode == 0 and re.search(rb"(?m)^Status: ok\s*$", output) is not None
                             and PACKAGE.encode() in output)
        initial_pid = harness.poll(12, lambda: tv.shell("pidof", PACKAGE, check=False))
        phase["foreground"] = bool(harness.poll(10, lambda: app_window(tv)))
        # A bounded observation after launch, including an explicit same-process check.
        time.sleep(6)
        phase["stable_process"] = bool(initial_pid and re.fullmatch(r"\d+", initial_pid)
                                       and tv.shell("pidof", PACKAGE, check=False) == initial_pid)
        log = tv.adb("logcat", "-d", "-v", "epoch", "-b", "main", "-b", "system", "-b", "crash",
                     "-b", "events", timeout=18)
        (tv.out / (label + "-logcat.txt")).write_bytes(log.stdout)
        text = harness.decoded(log.stdout)
        phase.update(crash_window(text, started_ms))
        phase["crash_or_anr"] = phase["app_crash"] or phase["app_anr"]
    except Exception:
        # Partial phase data are reported, and fresh APK identity still gates the replacement.
        return False
    return phase["leanback"] and phase["foreground"] and phase["stable_process"] and not phase["crash_or_anr"]


def passive_inventory(tv, private, report):
    try:
        from passive_focus import read_only_hazard

        result = tv.adb("install", "--no-streaming", str(private / "focus-probe.apk"), timeout=65, check=False)
        report["passive_observer_installed"] = result.returncode == 0 and result.stdout.strip().splitlines()[-1:] == [b"Success"]
        if report["passive_observer_installed"] and app_window(tv):
            report["passive_observation"] = read_only_hazard(tv)
    except Exception:
        # A separate observation does not change the finished package and launch results.
        return


def device_run(harness, private, out, report, pair=UPGRADE_FIXTURES):
    args = SimpleNamespace(avd="apple-tv-private", serial=SERIAL, boot_timeout=360,
                           probe_apk=private / "arm-probe.apk", adb=harness.sdk_binary("platform-tools/adb", "adb"),
                           emulator=harness.sdk_binary("emulator/emulator", "emulator"),
                           aapt=harness.sdk_binary("build-tools/35.0.0/aapt", "aapt"))
    device = {"app_launch": "not-run"}
    tv = harness.Tv(args, out, device)
    baseline, upgrade = pair["baseline"], pair["upgrade"]
    old, new = private / "baseline.apk", private / "upgrade.apk"
    old_activity = input_component(harness, tv, old, baseline)
    new_activity = input_component(harness, tv, new, upgrade)
    with harness.exclusive(SERIAL):
        try:
            report["stage"] = "boot"
            tv.start()
            require(device["device"]["api"] == "34" and has_kvm_vm(tv.owned.pid))
            report["api34_leanback_kvm"] = True
            report["stage"] = "jni"
            tv.run_probe()
            report["armv7_jni"] = True
            report["stage"] = "baseline-install"
            tv.install(old, PACKAGE)
            report["baseline_fresh_install"] = True
            user = tv.require_installed_fixture(PACKAGE, baseline.sha256)
            report["baseline_installed_digest"] = True
            report["stage"] = "baseline-state"
            before = snapshot(tv, user)
            require(before.code == int(baseline.version_code))
            report["baseline_package_state"] = True
            report["baseline_launch_ok"] = launch(harness, tv, old_activity, user, "baseline", report["baseline_launch"])
            # Separate whole-second PM wall-clock timestamps. Recheck the exact starting bytes.
            time.sleep(2.1)
            tv.require_installed_fixture(PACKAGE, baseline.sha256, previous_user=user)
            report["stage"] = "replacement"
            report["replacement_accepted"] = replacement(tv, new)
            if not report["replacement_accepted"]:
                tv.require_installed_fixture(PACKAGE, baseline.sha256, previous_user=user)
                report["rejected_update_left_baseline"] = snapshot(tv, user) == before
                return
            report["stage"] = "upgrade-state"
            current_user = tv.require_installed_fixture(PACKAGE, upgrade.sha256, previous_user=user)
            report["upgrade_installed_digest"] = True
            after = snapshot(tv, current_user)
            changes = change_checks(before, after, baseline, upgrade)
            report.update(changes)
            report["pm_update_verified"] = all(value is not False for value in changes.values())
            report["stage"] = "upgrade-launch"
            report["upgrade_launch_ok"] = launch(harness, tv, new_activity, current_user, "upgrade", report["upgrade_launch"])
            report["stage"] = "complete"
            report["ok"] = report["pm_update_verified"] and report["baseline_launch_ok"] and report["upgrade_launch_ok"]
            if pair is UPGRADE_FIXTURES and report["pm_update_verified"] and report["upgrade_launch_ok"]:
                passive_inventory(tv, private, report)
        finally:
            # This Tv owns only the disposable emulator; avoid the harness shared-device uninstall path.
            if tv.owned:
                tv.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("private_dir", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    empty_phase = {"leanback": None, "foreground": None, "stable_process": None, "crash_or_anr": None}
    report = {"stage": "fixture", "ok": False, "pm_update_verified": False,
              "app_value_preservation_tested": False, "baseline_launch": empty_phase.copy(),
              "upgrade_launch": empty_phase.copy()}
    try:
        source, private = args.checkout.resolve(strict=True), args.private_dir.resolve(strict=True)
        temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
        require(private.is_relative_to(temp) and private != temp and not private.is_relative_to(source)
                and not private.is_relative_to(Path(__file__).resolve().parents[1]))
        commit = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True,
                                check=True, timeout=5).stdout.decode().strip()
        selector = os.environ.get("TV_FIXTURE", "W19")
        require(selector in ("W19", "U22", "U23", "U24"))
        if selector == "U24":
            pair = u24_upgrade_pair()
        else:
            pair = {"W19": UPGRADE_FIXTURES, "U22": U22_UPGRADE_FIXTURES, "U23": U23_UPGRADE_FIXTURES}[selector]
        expected_source = pair["upgrade"].source if selector != "W19" else FIXTURES["W19"].source
        require(commit == expected_source)
        report["fixture_pair"] = pair["baseline"].label + "-" + pair["upgrade"].label
        sys.path.insert(0, str(source / "tools"))
        import test_android_tv as harness

        out = private / "upgrade-evidence"
        out.mkdir(mode=0o700)
        device_run(harness, private, out, report, pair)
    except StateReadError as error:
        report["pm_field_error"] = error.field
    except Exception:
        pass  # Diagnostics are private; stdout contains only this fixed schema.
    print(json.dumps(report, sort_keys=True), flush=True)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
