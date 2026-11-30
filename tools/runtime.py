"""Run the reviewed Android TV harness and release only bounded diagnostic fields."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from crash_summary import mark, summarize
from fixtures import selected


SERIAL = "emulator-5554"
PIN = selected()
INSTALL_ERRORS = (
    "INSTALL_FAILED_NO_MATCHING_ABIS", "INSTALL_FAILED_INSUFFICIENT_STORAGE",
    "INSTALL_FAILED_MISSING_SHARED_LIBRARY", "INSTALL_FAILED_INVALID_APK",
    "INSTALL_FAILED_MISSING_SPLIT", "INSTALL_FAILED_VERSION_DOWNGRADE",
    "INSTALL_FAILED_OLDER_SDK", "INSTALL_FAILED_UPDATE_INCOMPATIBLE",
    "INSTALL_FAILED_DEXOPT", "INSTALL_PARSE_FAILED_NO_CERTIFICATES",
    "INSTALL_PARSE_FAILED_BAD_MANIFEST", "INSTALL_FAILED_INTERNAL_ERROR",
)
LAUNCH_ERRORS = {
    "Error type 3": "activity-missing",
    "Permission Denial": "permission-denied",
    "Status: timeout": "activity-timeout",
    "unable to resolve Intent": "intent-unresolved",
}
BOOT_ERRORS = {
    "Emulator process exited before boot; see emulator.log": "emulator-exited",
    "Android boot timed out while waiting for ADB / sys.boot_completed": "boot-timeout",
    "Emulator has no Android TV Leanback feature": "leanback-missing",
    "Emulator does not advertise ARMv7 in its supported and 32-bit ABI lists": "abi-unsupported",
    "No ARMv7 native bridge reported on this non-ARMv7 primary ABI": "bridge-missing",
    "Requested emulator port already has an ADB device": "serial-occupied",
    "unexpected Android API": "api-mismatch",
}


def classify_file(path, markers):
    if not path.is_file():
        return "not-observed"
    with path.open("rb") as stream:
        sample = stream.read(65536)
    return next((name for marker, name in markers.items() if marker.encode() in sample), "unclassified")


def has_kvm_vm(pid):
    """The emulator launcher can exec QEMU or keep it as a child process."""
    pending = [pid]
    visited = set()
    while pending:
        pid = pending.pop()
        if pid in visited:
            continue
        visited.add(pid)
        proc = Path("/proc") / str(pid)
        try:
            for fd in (proc / "fd").iterdir():
                try:
                    target = os.readlink(fd)
                except FileNotFoundError:
                    continue
                if re.fullmatch(r"anon_inode:(?:\[)?kvm-(?:vm|vcpu)(?::[0-9]+)?(?:\])?", target):
                    return True
            for children in (proc / "task").glob("*/children"):
                pending.extend(int(child) for child in children.read_text().split())
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return False


def run_visual(harness, tv, component, source, private, result):
    from w17_safe_visual import public_report

    script = Path(__file__).resolve().with_name("w17_safe_visual.py")
    report_path = private / "safe.json"
    env = dict(os.environ, W17_HARNESS_TOOLS=str(source / "tools"))
    flags = []
    if os.environ.get("TV_MODE") == "passive-trace":
        if PIN.label != "U21-DIAG":
            raise ValueError("unreviewed trace fixture")
        flags.append("--passive-top-trace")
    elif os.environ.get("TV_MODE") == "search-route":
        if PIN.label != "U21-DIAG":
            raise ValueError("unreviewed search route fixture")
        flags.append("--search-route")
    elif os.environ.get("TV_MODE") == "new-entry-route":
        if PIN.label != "U22-NEW-DIAG":
            raise ValueError("unreviewed New entry fixture")
        flags.append("--new-entry-route")
    elif os.environ.get("TV_MODE") == "calibrate":
        flags.append("--calibrate")
        plan = os.environ.get("TV_CALIBRATION_PLAN")
        if plan in ("right-only", "top-endpoints"):
            flags.append("--right-only")
        if plan == "top-endpoints":
            if PIN.label not in ("U19", "U21", "U23"):
                raise ValueError("unreviewed endpoint fixture")
            flags.append("--top-endpoints")
    with (tv.out / "visual-debug.log").open("wb") as debug:
        completed = subprocess.run(
            [sys.executable, "-B", str(script), "--serial", SERIAL, "--component", component,
             "--report", str(report_path), *flags],
            stdout=debug, stderr=subprocess.STDOUT, env=env, timeout=250, check=False,
        )
    result["visual"] = public_report(report_path)
    harness.require(completed.returncode == 0, "visual capture incomplete")


def device_run(harness, source, private, out, result):
    args = SimpleNamespace(
        avd="apple-tv-private", serial=SERIAL, boot_timeout=360, probe_apk=private / "arm-probe.apk",
        apk=private / "fixture.apk", full_case_video=False, reuse_installed=False,
        adb=harness.sdk_binary("platform-tools/adb", "adb"),
        emulator=harness.sdk_binary("emulator/emulator", "emulator"),
        aapt=harness.sdk_binary("build-tools/35.0.0/aapt", "aapt"),
    )
    report = {"armv7_jni": "not-run", "app_launch": "not-run", "cases": []}
    tv = harness.Tv(args, out, report)
    timeline = private / "crash-timeline.jsonl"
    os.environ["W17_CRASH_TIMELINE"] = str(timeline)
    result["stage"] = "fixture"
    harness.require(harness.file_hash(args.apk) == PIN.sha256, "fixture identity mismatch")
    badging = harness.decoded(harness.command([args.aapt, "dump", "badging", str(args.apk)]).stdout)
    component = harness.leanback_component(badging, harness.PACKAGE)
    version = r"^package: name='com\.apple\.android\.music' versionCode='" + re.escape(PIN.version_code) + (
        "' versionName='" + re.escape(PIN.version_name) + "'")
    harness.require(re.search(version, badging, re.M), "unexpected version")
    result["stage"] = "lock"
    with harness.exclusive(SERIAL):
        try:
            result["stage"] = "boot"
            tv.start()
            harness.require(report["device"]["api"] == "34", "unexpected Android API")
            result["boot_api34_leanback"] = True
            result["kvm_guest_vm"] = has_kvm_vm(tv.owned.pid)
            result["stage"] = "jni"
            tv.run_probe()
            result["armv7_jni"] = True
            result["stage"] = "focus-probe"
            focus_install = tv.adb("install", "--no-streaming", str(private / "focus-probe.apk"),
                                   timeout=65, check=False)
            harness.require(focus_install.returncode == 0 and
                            focus_install.stdout.strip().splitlines()[-1:] == [b"Success"],
                            "Focus observer could not be installed")
            result["focus_observer_installed"] = True
            result["stage"] = "install-launch"
            mark(tv, "before-install")
            tv.run_app([], args.apk, harness.PACKAGE)
            mark(tv, "after-initial-launch")
            result["stage"] = "installed-digest"
            tv.require_installed_fixture(harness.PACKAGE, PIN.sha256)
            result["installed_sha256_match"] = True
            result["stage"] = "visual"
            run_visual(harness, tv, component, source, private, result)
            mark(tv, "after-visual")
            result["stage"] = "post-visual"
            harness.require(bool(tv.shell("pidof", harness.PACKAGE, check=False)), "app process absent")
            result["process_after_capture"] = True
        finally:
            result["fresh_install"] = tv.installed_app == harness.PACKAGE
            result["leanback_launch"] = report["app_launch"] == "passed"
            if not result["fresh_install"]:
                result["install_detail"] = classify_file(
                    out / (harness.PACKAGE + "-install.log"), {code: code for code in INSTALL_ERRORS})
            if result["fresh_install"] and not result["leanback_launch"]:
                result["launch_detail"] = classify_file(out / "app-launch.txt", LAUNCH_ERRORS)
            if result["stage"] == "post-visual" and result.get("process_after_capture"):
                result["stage"] = "diagnostics"
            try:
                tv.diagnostics()
            finally:
                if "crash_signals" in report:
                    seen = report["crash_signals"]
                    result["app_crash_or_anr"] = bool(seen)
                    for name, code in (("ANR", "anr"), ("Java/process crash", "process_crash"),
                                       ("native crash", "native_crash"), ("native loading error", "native_load")):
                        result[code] = name in seen
                try:
                    if (out / "logcat.txt").is_file():
                        try:
                            result["crash_detail"] = summarize(out / "logcat.txt", timeline, source)
                        except (OSError, ValueError, TypeError):
                            result["crash_detail"] = {"classification_available": False}
                        if os.environ.get("TV_MODE") == "passive-trace":
                            from passive_top_trace import summary
                            try:
                                result["top_trace"] = summary(out / "logcat.txt", timeline)
                            except (OSError, ValueError, TypeError):
                                result["top_trace"] = {"pid_window_verified": False}
                finally:
                    tv.close()
    result["stage"] = "kvm-evidence"
    harness.require(result["kvm_guest_vm"], "KVM guest context unavailable")
    result["stage"] = "complete"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("private_dir", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    result = {"fixture": PIN.label, "stage": "setup", "boot_api34_leanback": False, "kvm_guest_vm": False, "armv7_jni": False,
              "fresh_install": False, "leanback_launch": False, "installed_sha256_match": False,
              "app_crash_or_anr": None, "process_after_capture": False, "ok": False}
    try:
        private = args.private_dir.resolve(strict=True)
        source = args.checkout.resolve(strict=True)
        workflow = Path(__file__).resolve().parents[1]
        if any(private.is_relative_to(checkout) for checkout in (source, workflow)):
            raise ValueError("private directory inside a checkout")
        commit = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], check=True,
                                capture_output=True, timeout=5).stdout.decode().strip()
        if commit != PIN.source:
            raise ValueError("unreviewed harness")
        sys.path.insert(0, str(source / "tools"))
        import test_android_tv as harness

        out = private / "evidence"
        out.mkdir(mode=0o700)
        device_run(harness, source, private, out, result)
        result["ok"] = True
    except Exception as error:
        # Free-form exception strings can contain device commands or app content.
        if result["stage"] == "boot":
            result["boot_detail"] = BOOT_ERRORS.get(str(error), "unclassified")
    print(json.dumps(result, sort_keys=True, allow_nan=False), flush=True)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
