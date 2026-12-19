"""Restore the SDK versions selected in .env.example for one platform profile."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import zipfile

SOURCE = Path(__file__).resolve().parents[2]
SELECTION = {
    key: value
    for line in (SOURCE / ".env.example").read_text(encoding="utf-8").splitlines()
    if line and not line.startswith("#")
    for key, value in [line.split("=", 1)]
}
PACKAGES = {
    "salts-base": ("SALTS_BASE", "salts"),
    "cmeta": ("CMETA", "cmeta_cmeta"),
    "salts-utils": ("SALTS_UTILS", "data_bind"),
}
RE2C = {
    "schema": 1,
    "source": {
        "kind": "package",
        "feed": "https://nuget.pkg.github.com/qigao/index.json",
        "id": "Qigao.Re2c.Binary",
        "version": "4.6.7",
    },
    "sha256": "fe3c64ef3c25a28a9e5143bf2e85e3a7f25691f9bf47bec490f3e6be8e461305",
}


def capture(*args):
    return json.loads(subprocess.check_output(args, text=True, encoding="utf-8"))


def verify_digest(path, expected, size):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if path.stat().st_size != size or expected != actual:
        raise ValueError(f"SDK archive size or checksum mismatch: {path.name}")


def release_asset(transport, repository, version, destination, asset):
    name = asset["name"]
    url = f"https://github.com/{repository}/releases/download/v{version}/{name}"
    if Path(name).name != name or asset["browser_download_url"] != url:
        raise ValueError(f"Noncanonical SDK asset: {name}")
    path = destination / name
    digest = asset["digest"].removeprefix("sha256:")
    transport.verified_download(url, path, digest, asset["size"])
    verify_digest(path, digest, asset["size"])
    return path


def restore_slate(transport, host, destination):
    lock = json.loads(Path(__file__).with_name("slate.lock.json").read_text(encoding="utf-8"))
    version = lock["version"]
    repository = "qigao/slates-build"
    archive_root = f"slate-{version}-{host}"
    windows = host.startswith("windows-")
    filename = f"{archive_root}.zip" if windows else f"{archive_root}.tar.gz"
    archive = release_asset(transport, repository, version, destination, {
        "name": filename,
        "browser_download_url": f"https://github.com/{repository}/releases/download/v{version}/{filename}",
        **lock["assets"][host],
    })
    if windows:
        with zipfile.ZipFile(archive) as payload:
            payload.extractall(destination)
    else:
        with tarfile.open(archive) as payload:
            payload.extractall(destination, filter="data")
    root = destination / archive_root
    executable = root / "bin" / ("slate.exe" if windows else "slate")
    if not (root / "share/slates/ninja-rules.json").is_file():
        raise ValueError(f"Slate templates are missing from {filename}")
    if subprocess.check_output([executable, "--version"], text=True).strip() != f"slate {version}":
        raise ValueError(f"Slate version differs from the pin: {filename}")
    return root, {"version": version, "sha256": lock["assets"][host]["digest"].removeprefix("sha256:")}


def verify_package(root, target, version):
    path = root / "share" / "slate" / target / "pkg.json"
    package = json.loads(path.read_text(encoding="utf-8-sig"))
    if package["name"] != target or package["version"] != version:
        raise ValueError(f"Unexpected Slate package identity: {path}")


def restore_sdk(transport, name, version_key, target, profile, destination, base):
    version = SELECTION[f"{version_key}_VERSION"]
    repo = f"qigao/{name}"
    release = capture("gh", "api", f"repos/{repo}/releases/tags/v{version}")
    assets = {item["name"]: item for item in release["assets"]}
    manifest_file = release_asset(transport, repo, version, destination, assets[f"{name}-{version}-manifest.json"])
    manifest = json.loads(manifest_file.read_text(encoding="utf-8-sig"))
    if manifest["version"] != version or manifest["repository"].removeprefix("https://github.com/") != repo:
        raise ValueError(f"Upstream manifest identity mismatch: {repo}")
    [sdk] = (row for row in manifest["sdks"] if row.get("platform", row.get("profile")) == profile)
    filename = sdk.get("file", sdk.get("asset"))
    archive = release_asset(transport, repo, version, destination, assets[filename])
    verify_digest(archive, sdk["sha256"], sdk["sizeBytes"])
    details = sdk.get("sdk_manifest", sdk)
    if base and details["base"]["sha256"] != base["sha256"]:
        raise ValueError(f"{repo} was built against a different Base SDK")
    if name == "cmeta":
        selected = SELECTION["CMETA_REF"]
        tag = capture("gh", "api", f"repos/{repo}/git/ref/tags/v{version}")["object"]
        if (manifest["commit"] != selected or tag["type"] != "commit"
                or tag["sha"] != selected):
            raise ValueError("CMeta release commit differs from .env.example")
        # The released archive is qualified at the PR merge checkout. The
        # immutable release tag identifies its squash-merged source tree.
        expected_tree = capture("gh", "api", f"repos/{repo}/git/commits/{selected}")["tree"]["sha"]
        checkout = sdk["checkout"]
        checkout_tree = capture("gh", "api", f"repos/{repo}/git/commits/{checkout}")["tree"]["sha"]
        if checkout_tree != expected_tree:
            raise ValueError("CMeta SDK checkout tree differs from the selected release")
    if name == "salts-utils" and details["cmeta_ref"] != SELECTION["CMETA_REF"]:
        raise ValueError("SaltsUtils was built against a different CMeta commit")

    root = destination / name
    root.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(root, filter="data")
    verify_package(root, target, version)
    return root, {"version": version, "sha256": sdk["sha256"], "commit": manifest["commit"]}


def restore_cnet(transport, profile, destination, base):
    version = SELECTION["SALTS_CNET_VERSION"]
    repository = "qigao/salts-cnet"
    rid = {
        "windows-llvm-mingw-x64": "windows-x64",
        "windows-llvm-mingw-arm64": "windows-arm64",
        "linux-clang-x64": "linux-x64",
        "linux-clang-arm64": "linux-arm64",
        "macos-clang-arm64": "macos-arm64",
        "android-x64": "android-x64",
        "android-arm64": "android-arm64",
    }[profile]
    pin = json.loads(Path(__file__).with_name("cnet-release-lock.json").read_text(encoding="utf-8"))
    if pin["repository"] != repository or pin["version"] != version:
        raise ValueError("CNet version selection differs from the explicit release lock")
    release = capture("gh", "api", f"repos/{repository}/releases/tags/v{version}")
    if release["id"] != pin["release_id"] or release["target_commitish"] != pin["source"]:
        raise ValueError("CNet release identity changed")
    if release["draft"] or release["prerelease"] or release["tag_name"] != f"v{version}":
        raise ValueError("CNet must be the selected stable release")
    assets = {item["name"]: item for item in release["assets"]}
    selected_manifest = assets[pin["manifest"]["name"]]
    if selected_manifest["digest"] != "sha256:" + pin["manifest"]["sha256"] or selected_manifest["size"] != pin["manifest"]["size"]:
        raise ValueError("CNet published manifest differs from the locked bytes")
    path = release_asset(transport, repository, version, destination, selected_manifest)
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    if (manifest["version"] != version or manifest["repository"] != repository
            or manifest["tag"] != f"v{version}" or manifest["base_version"] != base["version"]
            or manifest["cache_source"] != pin["cache_source"]):
        raise ValueError("CNet release was built against a different SDK family")
    if manifest["commit"] != pin["source"] or str(manifest["ci"]["runId"]) != pin["producer"]:
        raise ValueError("CNet manifest differs from the exact published producer")
    producer = capture("gh", "api", f"repos/{repository}/actions/runs/{manifest['ci']['runId']}")
    if producer["conclusion"] != "success" or producer["head_sha"] != manifest["commit"]:
        raise ValueError("CNet release lacks a successful exact-source producer run")
    sdk, = (row for row in manifest["sdks"] if row["profile"] == rid)
    expected = pin["assets"][sdk["file"]]
    if sdk["sha256"] != expected["sha256"] or sdk["sizeBytes"] != expected["size"]:
        raise ValueError("CNet profile archive differs from the explicit release lock")
    archive = release_asset(transport, repository, version, destination, assets[sdk["file"]])
    verify_digest(archive, sdk["sha256"], sdk["sizeBytes"])
    root = destination / "salts-cnet"
    root.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(root, filter="data")
    embedded = json.loads((root / "salts-cnet-sdk-manifest.json").read_text(encoding="utf-8-sig"))
    if (embedded != sdk["sdk_manifest"] or embedded["source"] != manifest["commit"]
            or embedded["version"] != version or embedded["profile"] != rid
            or embedded["cache_source"] != pin["cache_source"]):
        raise ValueError("CNet embedded provenance mismatch")
    verify_package(root, "cnet", version)
    return root, {"version": version, "sha256": sdk["sha256"], "commit": manifest["commit"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--triplet", required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--upstream-dir", type=Path, default=SOURCE / "build" / "upstream",
                        help="directory containing the pinned vcpkg-cache checkout and restored profiles")
    args = parser.parse_args()
    upstream_dir = args.upstream_dir.resolve()
    infra = upstream_dir / "vcpkg-cache"
    tag = f"v{SELECTION['VCPKG_CACHE_VERSION']}"
    subprocess.run(["git", "-C", infra, "describe", "--tags", "--exact-match", "--match", tag],
                   check=True, stdout=subprocess.DEVNULL)
    spec = importlib.util.spec_from_file_location("cache_transport", infra / "scripts" / "setup-compiler-toolchain.py")
    transport = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transport)
    restore = [sys.executable, str(infra / "scripts" / "restore-native-dependency.py")]
    destination = upstream_dir / args.profile
    destination.mkdir(parents=True)
    environment = {key: SELECTION[key] for key in
                   ("VCPKG_CACHE_VERSION", "SALTS_BASE_VERSION", "SALTS_CNET_VERSION",
                    "CMETA_VERSION", "SALTS_UTILS_VERSION")}
    os.environ.update(environment)

    versions = {}
    for name, (version_key, target) in PACKAGES.items():
        root, versions[name] = restore_sdk(transport, name, version_key, target, args.profile,
                                           destination, versions.get("salts-base"))
        environment[f"{version_key}_ROOT"] = root.as_posix()

    root, versions["salts-cnet"] = restore_cnet(transport, args.profile, destination, versions["salts-base"])
    environment["SALTS_CNET_ROOT"] = root.as_posix()

    selection = destination / "vcpkg-release.json"
    selection.write_text(json.dumps({
        "schema": 1,
        "source": {"kind": "github-release", "repository": "qigao/vcpkg-cache",
                   "version_env": "VCPKG_CACHE_VERSION", "asset": f"installed-{args.triplet}.tar.xz"},
    }), encoding="utf-8")
    cache_lock = destination / "vcpkg.lock.json"
    subprocess.run([*restore, "resolve-release", str(selection), "--output-lock", str(cache_lock)], check=True)
    cache = capture(*restore, "locked", str(cache_lock),
                    "--destination", str(destination / "vcpkg"), "--payload", "vcpkg_installed")
    environment["VCPKG_INSTALLED_DIR"] = cache["root"]
    environment["VCPKG_CACHE_REPOSITORY_ROOT"] = infra.as_posix()

    lock = destination / "re2c.lock.json"
    lock.write_text(json.dumps(RE2C), encoding="utf-8")
    tool_suffix = ".exe" if args.host.startswith("windows-") else ""
    re2c = capture(*restore, "locked", str(lock), "--destination", str(destination / "re2c"),
                   "--payload", f"tools/{args.host}", "--executable", f"bin/re2c{tool_suffix}")
    environment["SALTSNET_RE2C_ROOT"] = re2c["root"]
    lemon = capture(*restore, "locked", str(SOURCE / "slates" / "lemon.lock.json"),
                    "--destination", str(destination / "lemon"), "--payload", f"tools/{args.host}",
                    "--require", "share/lemon/lempar.c", "--require", "share/lemon/source.json",
                    "--executable", f"bin/lemon{tool_suffix}")
    environment["LEMON_ROOT"] = lemon["root"]
    slate, slate_input = restore_slate(transport, args.host, destination)

    provenance = destination / "inputs.json"
    provenance.write_text(json.dumps({
        "sdks": versions,
        "vcpkg_cache": {"version": environment["VCPKG_CACHE_VERSION"], "sha256": cache["sha256"]},
        "re2c": {"version": RE2C["source"]["version"], "sha256": re2c["sha256"]},
        "lemon": {"version": lemon["source"]["version"], "sha256": lemon["sha256"]},
        "slate": slate_input,
    }, indent=2), encoding="utf-8")
    environment["SALTSNET_INPUTS"] = provenance.as_posix()
    with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as output:
        for key, value in environment.items():
            print(f"{key}={value}", file=output)
    with Path(os.environ["GITHUB_PATH"]).open("a", encoding="utf-8") as output:
        print((slate / "bin").as_posix(), file=output)


if __name__ == "__main__":
    main()
