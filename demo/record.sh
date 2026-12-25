#!/bin/bash
# Films the real DayPaw cat and the real daily note, for one made-up day. Runs on a throwaway GitHub Mac,
# never on a personal one: it changes the wallpaper and desktop settings. Output goes to demo/out.
set -x
[ "$GITHUB_ACTIONS" = true ] || { echo "Run this only on GitHub Actions."; exit 1; }
cd "$(dirname "$0")/.."; OUT=$PWD/demo/out; W=/tmp/daypaw-demo; mkdir -p "$OUT" "$W"; rm -f /tmp/daypaw-demo-*
# the cat asks macOS to stay out of recordings, and GitHub's Macs have Reduce Motion on; only this throwaway copy ignores both
sed -e 's/view\.still = NSWorkspace.*/view.still = false/' -e 's/w\.sharingType = \.none/w.sharingType = .readOnly/' daypaw/cat.swift > "$W/cat.swift"
grep -c 'sharingType = .readOnly' "$W/cat.swift" || exit 1
swiftc -O "$W/cat.swift" -o "$W/cat" & C=$!
APP="$W/Windows.app/Contents"; mkdir -p "$APP/MacOS"
swiftc -parse-as-library -O demo/Windows.swift -o "$APP/MacOS/Windows" || exit 1
cat > "$APP/Info.plist" <<P
<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.daypaw.demo.windows</string><key>CFBundleName</key><string>Editor</string><key>CFBundleExecutable</key><string>Windows</string><key>CFBundlePackageType</key><string>APPL</string><key>NSHighResolutionCapable</key><true/></dict></plist>
P
codesign -s - -f "$W/Windows.app"; wait $C || exit 1
# one made-up day, then DayPaw's own commands on it
D="$HOME/Library/Application Support/DayPaw"; DAY=$(python3 demo/seed.py "$D" "$HOME/Projects"); echo "$DAY"
python3 -m daypaw today --date yesterday | tee "$OUT/today.txt"
date +%T; python3 -m daypaw export --date yesterday; date +%T
NOTE="$HOME/Projects/vault/Daily/$DAY.md"; cp "$NOTE" "$OUT/note.md"; head -45 "$NOTE"
pkill ollama
# a calm desktop
defaults write com.apple.finder CreateDesktop -bool false; killall Finder
defaults write com.apple.dock autohide -bool true; killall Dock; sleep 2
osascript -e "tell application \"System Events\" to tell every desktop to set picture to \"$PWD/demo/wallpaper.png\""; sleep 2
echo "{\"last_tick_utc\": $(( $(date +%s) + 60 )), \"last_result\": \"recorded\", \"state\": \"active\", \"problems\": [], \"activities_logged\": 41}" > "$W/status.json"
open "$W/Windows.app" --args "$NOTE"; sleep 4
screencapture -x "$OUT/before.png"
( screencapture -v -V 17 -x "$W/raw.mov"; echo "recorder ended: $?" ) & R=$!
sleep 3; touch /tmp/daypaw-demo-go; sleep 0.6
"$W/cat" --status "$W/status.json" & K=$!
sleep 5.8; touch /tmp/daypaw-demo-note; sleep 1.2; screencapture -x "$OUT/note.png"; sleep 1.2; touch /tmp/daypaw-demo-scroll
wait $R; screencapture -x "$OUT/after.png"; kill $K
cp "$W/raw.mov" "$OUT/daypaw-raw.mov"; ls -la "$OUT"
exit 0
