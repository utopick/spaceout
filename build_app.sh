#!/bin/sh
# Builds dist/Space Out.app (a native window around the dashboard, with its own Python) and dist/Space Out.zip to share.
set -e
cd "$(dirname "$0")"
APP="dist/Space Out.app"
rm -rf "$APP" "dist/Space Out.zip"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp server.py index.html "$APP/Contents/Resources/"

# Bundle a relocatable Python so the other Mac needs nothing installed. Uses the newest one uv has
# already downloaded (python-build-standalone); `uv python install 3.12` gets one if there is none.
# shortcut: only this Mac's CPU type is bundled; on the other type the launcher falls back to the system python3.
PYSRC=$(ls -d "$(uv python dir 2>/dev/null)"/cpython-3.*-macos-*-none 2>/dev/null | while read -r d; do [ -L "$d" ] || echo "$d"; done | sort -V | tail -1)
if [ -n "$PYSRC" ]; then
  PY="$APP/Contents/Resources/python"
  cp -R "$PYSRC" "$PY"
  # drop what the server never uses: tests, GUI toolkits, pip, headers, static libs
  rm -rf "$PY/include" "$PY/share" "$PY"/lib/tcl* "$PY"/lib/tk* "$PY"/lib/itcl* "$PY"/lib/thread* "$PY"/lib/libtcl* "$PY"/lib/libtk* "$PY/lib/pkgconfig"
  L=$(echo "$PY"/lib/python3.*)
  rm -rf "$L/test" "$L/idlelib" "$L/tkinter" "$L/turtledemo" "$L/ensurepip" "$L/site-packages" "$L/lib2to3" "$L/pydoc_data" "$L"/config-3.*
  find "$PY" -name __pycache__ -type d -prune -exec rm -rf {} +
  echo "Bundled $(basename "$PYSRC")"
else
  echo "No uv-managed Python found: building WITHOUT a bundled Python (the app will need python3 installed)."
fi

# The app itself: a small native window (macos/app.swift) around the dashboard. Built for both CPU types.
command -v swiftc >/dev/null || { echo "swiftc not found: install Apple's Command Line Tools (xcode-select --install)"; exit 1; }
T=$(mktemp -d)
for arch in arm64 x86_64; do
  swiftc -O -target "$arch-apple-macos12" -o "$T/$arch" macos/app.swift
done
lipo -create "$T/arm64" "$T/x86_64" -output "$APP/Contents/MacOS/space-out"

cp macos/icon.icns "$APP/Contents/Resources/"  # drawn in macos/icon.svg
rm -rf "$T"

cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Space Out</string>
  <key>CFBundleIdentifier</key><string>local.space-out</string>
  <key>CFBundleExecutable</key><string>space-out</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>NSAppleEventsUsageDescription</key><string>Space Out uses Finder to move files to the Trash and to quit apps before cleaning them.</string>
  <key>NSDocumentsFolderUsageDescription</key><string>Space Out measures how much space your Documents use.</string>
  <key>NSDownloadsFolderUsageDescription</key><string>Space Out measures how much space your Downloads use.</string>
  <key>NSDesktopFolderUsageDescription</key><string>Space Out measures how much space your Desktop uses.</string>
</dict></plist>
EOF

# Ad-hoc sign the bundle as one unit. Without it macOS kills the bundled Python on a Mac that
# downloaded the app (the python binary is then judged on its own instead of as part of the app).
codesign --force --deep -s - "$APP" 2>/dev/null
codesign --verify --deep "$APP"

ditto -c -k --keepParent "$APP" "dist/Space Out.zip"
echo "Built $APP and dist/Space Out.zip"
