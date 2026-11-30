"""Trusted mapping of fixture selectors to signed bytes and public source commits."""
from dataclasses import dataclass
import os
import re
import sys


@dataclass(frozen=True)
class Fixture:
    label: str
    name: str
    size: int
    sha256: str
    source: str | None
    version_code: str = "1614"
    version_name: str = "7.0.0"


FIXTURES = {
    "W17": Fixture("W17", "Apple Music TV.8.17 Emulator-Test.apk", 94_949_864,
                   "1d847db46ee8268d7a9efb1990ff27b70c0ae09279f8e6697b34ab80655b9644",
                   "93cd61cf42c8bd8876a6a1a53b473d2b9b13af40"),
    "W18": Fixture("W18", "Apple Music TV W18.apk", 94_958_056,
                   "5fa7a520805bebc2ef51762958baf87644c84cebaef0d5f1c07f024410eae044",
                   "b1367bf622721c60b0e1d46697c32d594640f290"),
    "W19": Fixture("W19", "Apple Music TV W19.apk", 94_958_056,
                   "1f55b791c258b0f1fbf2c76bfb206963305d5b835097204df2a072de5096bab6",
                   "f9e4fb7c21429c8f6434608f6809fbfd6d1e8689"),
}

UPGRADE_FIXTURES = {
    "baseline": Fixture("TV.7", "Apple Music TV.7.apk", 97_950_913,
                        "c6d4ed4c5fc0b5aabf62a773112b25d35a1658147506e95fcb1b085a09bf8259",
                        None, "1621", "7.0.0-TV.7"),
    "upgrade": Fixture("U19", "Apple Music TV U19.apk", 94_958_056,
                       "2dc8fef669c7f8b7db5aa6e5c0a709028fd33ce56c6d75b9c0a0c670d3780beb",
                       FIXTURES["W19"].source, "1622", "7.0.0"),
}

CALIBRATION_FIXTURES = {
    "U19": UPGRADE_FIXTURES["upgrade"],
    "U21": Fixture("U21", "Apple Music TV U21.apk", 94_441_761,
                   "42c074c9d7fefb37fcb4854db294ce3c7082c1c7eca52189e74b766dca2f0278",
                   "b2d12ce401c2cb776ccdc2fec896bd6232b19192", "1623", "7.0.0"),
}
DIAGNOSTIC_FIXTURE = Fixture("U21-DIAG", "Apple Music TV U21-Diagnose.apk", 94_445_857,
                             "269df3f915453bcc0ab9fc7d616ef39346905cb6fa0c08079b0ac038cb766357",
                             "591c01d5b77108d7b1fd1a500a2f2e08a4614354", "1623", "7.0.0")
NEW_ENTRY_DIAGNOSTIC = Fixture("U22-NEW-DIAG", "Apple Music TV U22-Einstiegsdiagnose.apk", 94_449_953,
                               "4f80ec2731ee3bb2f99d9a1c535fa6c1cc91896fa16305f1571ed1078d8e3b28",
                               "2d5252666a26e112ca5be8f1fb6dffdecd0196c4", "1624", "7.0.0")

U22_UPGRADE_FIXTURES = {
    "baseline": CALIBRATION_FIXTURES["U21"],
    "upgrade": Fixture("U22", "Apple Music TV U22.apk", 94_445_857,
                       "883cf19a5a4178205fbbfd68b30d59a79aea5da0d1069023fd3429c05b2124ea",
                       "dfefa4b19ab703d457d38efb0574eaec14a81d27", "1624", "7.0.0"),
}

U23_UPGRADE_FIXTURES = {
    "baseline": U22_UPGRADE_FIXTURES["upgrade"],
    "upgrade": Fixture("U23", "Apple Music TV U23.apk", 94_482_721,
                       "d7079eb9acbf2bc632c2d8198f37ad0b2937ed1aa500f6c9cbe0b37755c258bb",
                       "72b4b767c7eb7860ae8b1fa9d0df53754d8a8771", "1625", "7.0.0"),
}


# Set only from the reviewed, signed U24 artifact and its published harness commit.
U24_SIGNED_IDENTITY: tuple[int, str, str] | None = (94_515_489,
    "835b61d8003e0a0abf06db85d818fc9e9afb5809c5dea0194b77d6a71bb8c0a2",
    "0e41d80849bcb874923a031797e072c0bd299ba8")


def u24_signed_fixture():
    if U24_SIGNED_IDENTITY is None:
        raise ValueError("U24 signed fixture has not been pinned")
    size, digest, source = U24_SIGNED_IDENTITY
    if (type(size) is not int or size <= 0 or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not re.fullmatch(r"[0-9a-f]{40}", source) or digest == U23_UPGRADE_FIXTURES["upgrade"].sha256):
        raise ValueError("invalid U24 signed identity")
    return Fixture("U24", "Apple Music TV U24.apk", size, digest, source, "1626", "7.0.0")


def u24_upgrade_pair():
    if (os.environ.get("TV_FIXTURE") != "U24" or os.environ.get("TV_MODE") != "upgrade"
            or os.environ.get("TV_CALIBRATION_PLAN") != "standard"):
        raise ValueError("unsupported U24 upgrade profile")
    return {"baseline": U23_UPGRADE_FIXTURES["upgrade"], "upgrade": u24_signed_fixture()}


def selected():
    key = os.environ.get("TV_FIXTURE", "W17")
    if os.environ.get("TV_MODE") == "focus-origin":
        if key == "U24" and os.environ.get("TV_CALIBRATION_PLAN") == "standard" and "TV_UPGRADE_ROLE" not in os.environ:
            return u24_signed_fixture()
        raise ValueError("unsupported focus origin fixture")
    if key == "U24":
        return u24_upgrade_pair()["upgrade"]
    if os.environ.get("TV_MODE") == "new-entry-route" and key == NEW_ENTRY_DIAGNOSTIC.label:
        return NEW_ENTRY_DIAGNOSTIC
    if (key == "U23" and os.environ.get("TV_MODE") == "calibrate"
            and os.environ.get("TV_CALIBRATION_PLAN") == "top-endpoints"):
        return U23_UPGRADE_FIXTURES["upgrade"]
    if os.environ.get("TV_MODE") == "upgrade" and key == "U23":
        return U23_UPGRADE_FIXTURES["upgrade"]
    if os.environ.get("TV_MODE") == "upgrade" and key == "U22":
        return U22_UPGRADE_FIXTURES["upgrade"]
    if os.environ.get("TV_MODE") in ("passive-trace", "search-route") and key == DIAGNOSTIC_FIXTURE.label:
        return DIAGNOSTIC_FIXTURE
    if os.environ.get("TV_MODE") == "calibrate" and key in CALIBRATION_FIXTURES:
        return CALIBRATION_FIXTURES[key]
    try:
        return FIXTURES[key]
    except KeyError:
        raise ValueError("unsupported fixture selector") from None


def transfer_fixture():
    role = os.environ.get("TV_UPGRADE_ROLE")
    if os.environ.get("TV_MODE") == "focus-origin" or role is None:
        return selected()
    key = os.environ.get("TV_FIXTURE")
    if key == "U24":
        if role not in ("baseline", "upgrade"):
            raise ValueError("unsupported upgrade role")
        return u24_upgrade_pair()[role]
    if key == "U23" and os.environ.get("TV_MODE") == "upgrade" and role in U23_UPGRADE_FIXTURES:
        return U23_UPGRADE_FIXTURES[role]
    if key == "U22" and os.environ.get("TV_MODE") == "upgrade" and role in U22_UPGRADE_FIXTURES:
        return U22_UPGRADE_FIXTURES[role]
    if key != "W19" or role not in UPGRADE_FIXTURES:
        raise ValueError("unsupported upgrade role")
    return UPGRADE_FIXTURES[role]


if __name__ == "__main__":
    try:
        print("source=" + selected().source)
    except ValueError:
        sys.exit("Unsupported fixture selector")
