#!/bin/sh
# Build standalone Kudanetes (k8d) natively with Kuda 0.16.0 (zero Go, zero CGO).
set -eu
root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"
compiler=${KUDA:-kuda}
out=${1:-dist/kudanetes}
outdir=$(dirname "$out")
mkdir -p "$outdir"
"$compiler" check --no-cache ./cmd/kudanetes
"$compiler" build --no-cache -o "$out" ./cmd/kudanetes
cp -f "$out" "$outdir/k8d"
ls -lh "$out" "$outdir/k8d"
