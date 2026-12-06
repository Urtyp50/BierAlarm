#!/bin/bash
# Build the BierAlarm iPhone app with kivy-ios and package an unsigned .ipa for sideloading
# (AltStore, SideStore or Sideloadly sign it with your own Apple ID).
#
#   ios/build.sh [work-dir]        default work dir: ios/work (kept between runs, so rebuilds are quick)
#
# Needs: macOS with Xcode, Homebrew packages autoconf automake libtool pkg-config, Python 3.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${1:-$REPO/ios/work}"
VERSION="$(sed -n 's/^version = //p' "$REPO/android/buildozer.spec")"
mkdir -p "$WORK"
cd "$WORK"

if [ ! -x venv/bin/toolchain ]; then
  python3 -m venv venv
  venv/bin/python -m pip install -q "kivy-ios==2025.5.17" "cython<3.1" certifi
fi
export PATH="$WORK/venv/bin:$PATH"
export SSL_CERT_FILE="$(venv/bin/python -c 'import certifi; print(certifi.where())')"
venv/bin/python "$REPO/ios/patch_kivy_ios.py"

# Xcode 26+ ships the Metal compiler (needed by SDL) as a separate download
xcodebuild -downloadComponent MetalToolchain >/dev/null 2>&1 || true

toolchain build python3 kivy
toolchain pip install "pypdf==6.21.4" certifi tzdata plyer

# app sources: the Android app plus the readers of the integration
python3 "$REPO/android/sync_core.py"
rm -rf app && mkdir app
cp "$REPO"/android/{main.py,fetcher.py,icon.png} app/
cp -R "$REPO/android/bieralarm" "$REPO/android/fonts" app/
find app -name __pycache__ -prune -exec rm -rf {} +

if [ ! -d bieralarm-ios ]; then
  toolchain create BierAlarm "$WORK/app"
fi
cd bieralarm-ios
grep -q BANotifier main.m || { printf '\n' >> main.m; cat "$REPO/ios/BANotifier.m" >> main.m; }
grep -q BALocation main.m || { printf '\n' >> main.m; cat "$REPO/ios/BALocation.m" >> main.m; }
sed -i '' 's/IPHONEOS_DEPLOYMENT_TARGET = [0-9.]*;/IPHONEOS_DEPLOYMENT_TARGET = 15.0;/' bieralarm.xcodeproj/project.pbxproj
/usr/libexec/PlistBuddy \
  -c "Set :CFBundleIdentifier io.github.urtyp50.bieralarm" \
  -c "Set :CFBundleDisplayName BierAlarm" \
  -c "Set :CFBundleShortVersionString $VERSION" \
  -c "Set :CFBundleVersion $VERSION" \
  bieralarm-Info.plist
/usr/libexec/PlistBuddy -c "Delete :NSLocationWhenInUseUsageDescription" bieralarm-Info.plist 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :NSLocationWhenInUseUsageDescription string 'BierAlarm zeigt die Märkte im Umkreis deines aktuellen Standorts. Der Standort bleibt am iPhone; an OpenStreetMap geht nur ein grob gerundeter Bereich.'" bieralarm-Info.plist
# app icon for the home screen
python3 - "$REPO/android/icon.png" <<'EOF' || true
import json, os, shutil, subprocess, sys
icon = sys.argv[1]
sets = [p for p in ("bieralarm/Images.xcassets/AppIcon.appiconset",) if os.path.isdir(p)]
for s in sets:
    contents = json.load(open(os.path.join(s, "Contents.json")))
    for img in contents.get("images", []):
        size = float(img["size"].split("x")[0]) * float(img.get("scale", "1x").rstrip("x"))
        name = f"icon-{int(size)}.png"
        subprocess.run(["sips", "-z", str(int(size)), str(int(size)), icon, "--out", os.path.join(s, name)],
                       check=True, capture_output=True)
        img["filename"] = name
    json.dump(contents, open(os.path.join(s, "Contents.json"), "w"), indent=2)
EOF

xcodebuild -project bieralarm.xcodeproj -scheme bieralarm -configuration Release \
  -sdk iphoneos -destination 'generic/platform=iOS' -derivedDataPath build \
  ARCHS=arm64 ONLY_ACTIVE_ARCH=NO \
  OTHER_LDFLAGS='$(inherited) -framework UserNotifications -framework CoreLocation' \
  CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY="" \
  build | grep -E "error:|BUILD (SUCCEEDED|FAILED)" || true

APP="build/Build/Products/Release-iphoneos/bieralarm.app"
[ -d "$APP" ] || { echo "Build fehlgeschlagen: $APP fehlt"; exit 1; }
rm -rf Payload && mkdir Payload && cp -R "$APP" Payload/
mkdir -p "$REPO/dist"
IPA="$REPO/dist/BierAlarm-$VERSION.ipa"
rm -f "$IPA" && zip -qry "$IPA" Payload
rm -rf Payload
echo "Fertig: $IPA"
