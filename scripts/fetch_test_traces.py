"""Download two small public Perfetto sample traces for the unit tests.

They come from the Perfetto project's own test-data bucket (the same files its
CI uses). Each download is checked against a SHA-256 so a corrupted or changed
file is never used. Saved to tests/unit/data/traces/ (git-ignored).

    python scripts/fetch_test_traces.py
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

BUCKET = "https://storage.googleapis.com/perfetto/test_data"
TRACES = {
    # a cold app start on an API 34 device: has the SurfaceFlinger frame timeline
    "api34_startup_cold.perfetto-trace": "1958521dc5128cd4eadd1df281e19987aded718750e6883f82ffd3b5eb529bd6",
    # a real boot trace: zygote -> system_server -> SystemUI -> launcher
    "android_boot.pftrace": "660231895e7c1816bcbd02771fdf825917ba0540124c3fdd174c1a91470b9448",
}
DEST = Path(__file__).resolve().parent.parent / "tests" / "unit" / "data" / "traces"


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    for name, sha in TRACES.items():
        out = DEST / name
        if out.exists() and hashlib.sha256(out.read_bytes()).hexdigest() == sha:
            print(f"ok      {name} (cached)")
            continue
        blob = urllib.request.urlopen(f"{BUCKET}/{name}-{sha}", timeout=120).read()
        if hashlib.sha256(blob).hexdigest() != sha:
            print(f"FAILED  {name}: checksum mismatch", file=sys.stderr)
            return 1
        out.write_bytes(blob)
        print(f"fetched {name} ({len(blob) // 1024} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
