#!/bin/env bash

set -euo pipefail

# Install a Kustomize release from kubernetes-sigs/kustomize.
#
# The version argument selects the release archive.
#
# Usage: setup-kustomize-with-retry.sh <version>
# Env:
#   KUSTOMIZE_DOWNLOAD_RETRIES - curl --retry count (default 5)
#   KUSTOMIZE_DOWNLOAD_RETRY_DELAY - curl --retry-delay seconds (default 2)
#
# When GITHUB_PATH is set, the install directory is appended so later
# GitHub Actions steps can run kustomize.

version="${1:?kustomize version required}"
retries="${KUSTOMIZE_DOWNLOAD_RETRIES:-5}"
retry_delay="${KUSTOMIZE_DOWNLOAD_RETRY_DELAY:-2}"

os="$(uname | tr '[:upper:]' '[:lower:]')"
arch="$(uname -m | tr '[:upper:]' '[:lower:]')"
case "${arch}" in
  x86_64)
    arch="amd64"
    ;;
  aarch64|arm64)
    arch="arm64"
    ;;
  *)
    printf "unsupported architecture: %s\n" "${arch}" >&2
    exit 1
    ;;
esac

url="https://github.com/kubernetes-sigs/kustomize/releases/download/kustomize%2Fv${version}/kustomize_v${version}_${os}_${arch}.tar.gz"
bin_dir="${HOME}/.local/bin"
target="${bin_dir}/kustomize"
tmp_dir="$(mktemp -d)"
archive="${tmp_dir}/kustomize.tgz"

cleanup() {
  rm -rf "${tmp_dir}"
}
trap cleanup EXIT

mkdir -p "${bin_dir}"

curl -fsSL \
  --retry "${retries}" \
  --retry-delay "${retry_delay}" \
  --retry-all-errors \
  -o "${archive}" \
  "${url}"

tar -xzf "${archive}" -C "${tmp_dir}"
mv "${tmp_dir}/kustomize" "${target}"
chmod +x "${target}"

if [[ -n "${GITHUB_PATH:-}" ]]; then
  printf '%s\n' "${bin_dir}" >> "${GITHUB_PATH}"
fi

"${target}" version
