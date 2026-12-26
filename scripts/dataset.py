"""Verify private local catalogue files. No download or extraction."""

import hashlib
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "dataset" / "twiggy_genie_v1"
HASHES = {
    "dishes.json": "c83e1dea36bc499cc46e5b01205694a7c3315d16720ab6caea08b3ed15b15c23",
    "restaurants.json": "4b5456c2fc5d90e8f641a93bf0ed376503597e3eab25f3b7b5b1142235eaed08",
}


def verify(folder=DATA):
    for name, digest in HASHES.items():
        path = folder / name
        if (
            not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest
        ):
            raise ValueError(
                f"Missing or unexpected {name}. Obtain the original JSON privately from the organizer."
            )


if __name__ == "__main__":
    verify()
    print("Verified both private catalogue files")
