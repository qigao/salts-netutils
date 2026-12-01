# SaltsNet in Docker

The root Dockerfile provides Slate, Ninja, Clang and LLVM on Ubuntu 24.04 for
Linux x64 and ARM64. It uses the same [Slate release lock](../slates/ci/slate.lock.json)
as CI.

```sh
docker build -t saltsnet-build-base:noble .
```

## Prepare the SDK inputs

The derived images expect an input image with the same compiler and SDK
profile as the [native build](../README.md#upstream-dependency-versions).
Use the directories from the restore receipts for the target SDKs and host
generators. For example, given a directory containing `salts-base/`,
`cmeta/`, `cnet/`, `vcpkg_installed/`, `re2c/` and `lemon/`, place those
directories under `/opt/salts-inputs` in an image based on
`saltsnet-build-base:noble` and set these variables.

```dockerfile
FROM saltsnet-build-base:noble
COPY . /opt/salts-inputs/
ENV SALTS_BASE_ROOT=/opt/salts-inputs/salts-base \
    CMETA_ROOT=/opt/salts-inputs/cmeta \
    SALTS_CNET_ROOT=/opt/salts-inputs/cnet \
    VCPKG_INSTALLED_DIR=/opt/salts-inputs/vcpkg_installed \
    SALTSNET_RE2C_ROOT=/opt/salts-inputs/re2c \
    LEMON_ROOT=/opt/salts-inputs/lemon
```

Tag the resulting input image `saltsnet-inputs:noble` or pass its name as
`SALTS_SDK_IMAGE` when building the derived images.

## Build SaltsNet and install its SDK

```sh
docker build -f docker/Dockerfile.build-example -t saltsnet-project-build .
docker build -f docker/Dockerfile.sdk -t saltsnet-sdk:noble .
```

The SDK image sets `SALTSNET_ROOT` to `/opt/saltsnet/release`. Downstream build
stages can import its [Slate package manifests](../README.md#use-the-installed-sdk).
For a deployment image, copy the resulting application and the shared
libraries it uses from `/opt/saltsnet/release/lib`.
