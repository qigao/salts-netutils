"""Prepare a release exclusively from successful product-native SDK archives."""
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import tarfile

ROOT = Path(__file__).resolve().parents[2]
VERSION = json.loads((ROOT / "slate.json").read_text(encoding="utf-8"))["version"]
SOURCE = os.environ["GITHUB_SHA"]
PROFILES = {
    "windows-llvm-mingw-x64": "qigao-x64-windows-llvm-mingw",
    "windows-llvm-mingw-arm64": "qigao-arm64-windows-llvm-mingw",
    "linux-clang-x64": "x64-linux", "linux-clang-arm64": "arm64-linux",
    "macos-clang-arm64": "arm64-osx", "android-x64": "x64-android",
    "android-arm64": "arm64-android",
}
PINS = dict(line.split("=", 1) for line in (ROOT / ".env.example").read_text().splitlines()
            if line and not line.startswith("#"))
VERSIONS = {name: PINS[key] for name, key in {
    "salts-base": "SALTS_BASE_VERSION", "cmeta": "CMETA_VERSION",
    "salts-utils": "SALTS_UTILS_VERSION", "salts-cnet": "SALTS_CNET_VERSION",
}.items()}
DIST = ROOT / "dist"
DIST.mkdir()
sdks = []
cache_sources = set()
for profile, triplet in PROFILES.items():
    name = f"salts-netutils-{VERSION}-{profile}.tar"
    src = ROOT / "build/qualified-sdk" / f"salts-netutils-sdk-{profile}" / name
    with tarfile.open(src, "r:") as tar:
        member, = (m for m in tar.getmembers() if m.name in ("saltsnet-sdk-manifest.json", "./saltsnet-sdk-manifest.json") and m.isfile())
        with tar.extractfile(member) as stream:
            data = json.loads(stream.read().decode("utf-8-sig"))
    if (data["version"] != VERSION or data["commit"] != SOURCE
            or data["profile"] != profile or data["triplet"] != triplet
            or data["native_tests"] != (not profile.startswith("android-"))):
        raise ValueError(f"Native SDK qualification identity mismatch: {profile}")
    deps = data["dependencies"]
    if {n: d["version"] for n, d in deps["sdks"].items()} != VERSIONS:
        raise ValueError(f"Native SDK dependency identity mismatch: {profile}")
    if not re.fullmatch(r"[0-9a-f]{40}", deps["cache_source"]):
        raise ValueError(f"Invalid infrastructure source: {profile}")
    cache_sources.add(deps["cache_source"])
    target = DIST / name
    shutil.copyfile(src, target)
    with target.open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
    sdks.append({"profile": profile, "file": name, "sha256": sha,
                 "sizeBytes": target.stat().st_size, "sdk_manifest": data})
if len(cache_sources) != 1:
    raise ValueError("The master checkout changed during the qualification matrix")
manifest = {
    "cache_source": cache_sources.pop(),
    "schema": 1, "repository": os.environ["GITHUB_REPOSITORY"], "version": VERSION,
    "tag": f"v{VERSION}", "commit": SOURCE,
    "ci": {"runId": os.environ["GITHUB_RUN_ID"], "runAttempt": os.environ["GITHUB_RUN_ATTEMPT"]},
    "sdks": sdks,
}
(DIST / f"salts-netutils-{VERSION}-manifest.json").write_text(
    json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
with (DIST / "SHA256SUMS").open("w", encoding="utf-8") as output:
    for path in sorted(DIST.glob("*")):
        if path.name != "SHA256SUMS":
            with path.open("rb") as stream:
                print(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {path.name}", file=output)
print(f"Assembled {len(sdks)} qualified native SDKs at {SOURCE}")
