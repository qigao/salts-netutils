# syntax=docker/dockerfile:1

FROM ubuntu:24.04

ARG TARGETARCH

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    ca-certificates \
    clang \
    curl \
    git \
    jq \
    llvm \
    ninja-build \
    tar \
    && rm -rf /var/lib/apt/lists/*

COPY slates/ci/slate.lock.json /tmp/slate.lock.json
RUN set -eu; \
    case "$TARGETARCH" in \
        amd64) host=linux-x64 ;; \
        arm64) host=linux-arm64 ;; \
        *) echo "Unsupported Slate host architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    version=$(jq -er '.version' /tmp/slate.lock.json); \
    digest=$(jq -er --arg host "$host" '.assets[$host].digest | sub("^sha256:"; "")' /tmp/slate.lock.json); \
    archive="slate-$version-$host.tar.gz"; \
    curl -fLsS "https://github.com/qigao/slates-build/releases/download/v$version/$archive" -o "/tmp/$archive"; \
    echo "$digest  /tmp/$archive" | sha256sum -c -; \
    mkdir /opt/slate; \
    tar xf "/tmp/$archive" -C /opt/slate --strip-components=1; \
    rm "/tmp/$archive" /tmp/slate.lock.json; \
    test "$(/opt/slate/bin/slate --version)" = "slate $version"

ENV PATH="/opt/slate/bin:$PATH"
WORKDIR /workspace
