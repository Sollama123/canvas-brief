#!/bin/sh
# Checks the Apple app's Canvas client on this Mac against a stubbed network. Nothing leaves the machine.
set -e
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
app=ios/CanvasApp
swiftc -parse-as-library -swift-version 5 scripts/canvas-test.swift "$app/Core/Util.swift" "$app/Integrations/School.swift" "$app/Integrations/CanvasLMS.swift" -o "$tmp/canvas-test"
"$tmp/canvas-test"
