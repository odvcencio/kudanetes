#!/bin/sh
# Cross-compile static release binaries for linux/amd64 and linux/arm64 with Kuda 0.16.0.
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"
compiler=${KUDA:-kuda}
reldir=${1:-dist/release}
rm -rf "$reldir"
mkdir -p "$reldir"

for plat in linux/amd64 linux/arm64; do
  os_arch=$(printf '%s' "$plat" | tr '/' '-')
  "$compiler" build --no-cache --platform="$plat" -o "$reldir/kudanetes-$os_arch" ./cmd/kudanetes
  cp -f "$reldir/kudanetes-$os_arch" "$reldir/k8d-$os_arch"
done

(cd "$reldir" && sha256sum kudanetes-* k8d-* > SHA256SUMS)
ls -lh "$reldir"
cat "$reldir/SHA256SUMS"
