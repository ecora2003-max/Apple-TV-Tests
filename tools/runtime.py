"""Run the pinned fresh-install harness and disclose only enumerated outcomes."""
import json
import subprocess
import sys
from pathlib import Path


def main():
    source, private = map(Path, sys.argv[1:])
    evidence = private / "launch"
    command = [sys.executable, "-B", str(source / "tools" / "test_android_tv.py"),
               "--avd", "apple-tv-private", "--serial", "emulator-5554",
               "--boot-timeout", "360", "--probe-apk", str(private / "arm-probe.apk"),
               "--apk", str(private / "fixture.apk"), "--out", str(evidence)]
    with (private / "harness.log").open("wb") as log:
        run = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
    result = json.loads((evidence / "result.json").read_text())
    timeline = [json.loads(line) for line in (evidence / "timeline.jsonl").read_text().splitlines()]
    gates = {
        "KVM TV boot API 34": result.get("device", {}).get("api") == "34"
                              and any(event.get("event") == "boot.ready" for event in timeline),
        "ARMv7 JNI": result.get("armv7_jni") == "passed",
        "W17 APK installed": any(event.get("event") == "install.ready" and
                                 event.get("package") == "com.apple.android.music" for event in timeline),
        "W17 Leanback launch and process": result.get("app_launch") == "passed",
        "W17 crash/ANR scan clear": result.get("crash_signals") == [],
        "launch harness": result.get("status") == "passed" and run.returncode == 0,
    }
    for name, passed in gates.items():
        print(("PASS " if passed else "UNVERIFIED ") + name)
    return 0 if all(gates.values()) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, OSError):
        sys.exit("INCOMPLETE pinned harness report unavailable")
