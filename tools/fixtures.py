"""Trusted mapping of fixture selectors to signed bytes and public source commits."""
from dataclasses import dataclass
import os
import sys


@dataclass(frozen=True)
class Fixture:
    label: str
    name: str
    size: int
    sha256: str
    source: str


FIXTURES = {
    "W17": Fixture("W17", "Apple Music TV.8.17 Emulator-Test.apk", 94_949_864,
                   "1d847db46ee8268d7a9efb1990ff27b70c0ae09279f8e6697b34ab80655b9644",
                   "93cd61cf42c8bd8876a6a1a53b473d2b9b13af40"),
    "W18": Fixture("W18", "Apple Music TV W18.apk", 94_958_056,
                   "5fa7a520805bebc2ef51762958baf87644c84cebaef0d5f1c07f024410eae044",
                   "b1367bf622721c60b0e1d46697c32d594640f290"),
}


def selected():
    key = os.environ.get("TV_FIXTURE", "W17")
    try:
        return FIXTURES[key]
    except KeyError:
        raise ValueError("unsupported fixture selector") from None


if __name__ == "__main__":
    try:
        print("source=" + selected().source)
    except ValueError:
        sys.exit("Unsupported fixture selector")
