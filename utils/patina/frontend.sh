#!/bin/bash
set -eu
# Xcode's driver supplies an Apple-only flag absent in the release sources.
# This adapter is for compile-only experiments.
args=()
for arg; do
  if [[ "$arg" != -stack-check ]]; then args+=("$arg"); fi
done
exec "${0%/*}/swift-frontend" "${args[@]}"
