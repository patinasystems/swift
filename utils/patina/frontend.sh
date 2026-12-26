#!/bin/bash
set -eu

# An Apple consumer must read a module serialized by its own frontend. Keep
# module emission and driver queries on Xcode. Only compile object jobs here.
if [[ ${1:-} != -frontend || ${2:-} != -c ]]; then
  exec /usr/bin/xcrun swift-frontend "$@"
fi

# Xcode's driver supplies an Apple-only flag absent in the release sources.
args=()
for arg; do
  if [[ "$arg" != -stack-check ]]; then args+=("$arg"); fi
done
exec "${0%/*}/swift-frontend" "${args[@]}"
