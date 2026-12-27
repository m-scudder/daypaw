#!/bin/bash
# Installs or updates DayPaw on a Mac, for the current user only (no sudo).
#
#   curl -fsSL https://raw.githubusercontent.com/m-scudder/daypaw/main/install.sh | bash
#
# It downloads the code from GitHub into ~/.daypaw/app, starts the recorder and
# helps with the one permission macOS needs. Your data is never touched.
set -euo pipefail
unset PYTHONPATH  # `daypaw update` passes one that points at the old copy

TARBALL="${DAYPAW_TARBALL:-https://github.com/m-scudder/daypaw/archive/refs/heads/main.tar.gz}"
HOME_DIR="$HOME/.daypaw"
APP="$HOME_DIR/app"
LABEL="${DAYPAW_LABEL:-com.daypaw}.recorder"

say() { printf '%s\n' "$*"; }
die() { printf 'DayPaw was not installed: %s\n' "$*" >&2; exit 1; }

find_python() {
    # Apple's own Python first: its place never changes, so macOS keeps the permission.
    local p
    for p in /usr/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
        if [ -x "$p" ] && "$p" -c 'import sqlite3, sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
            printf '%s' "$p"
            return 0
        fi
    done
    return 1
}

main() {
    [ "$(uname -s)" = Darwin ] || die "this installer is for macOS."
    [ "$(id -u)" -ne 0 ] || die "run it without sudo."

    if ! xcode-select -p >/dev/null 2>&1; then
        xcode-select --install >/dev/null 2>&1 || true
        say "DayPaw needs Apple's free command line tools. A window has opened to install them:"
        say "click Install, wait until it finishes, then run this same command again."
        exit 1
    fi
    local python
    python="$(find_python)" || die "Python 3.9 or later wasn't found. Run: xcode-select --install"

    local plist="$HOME/Library/LaunchAgents/$LABEL.plist" current=""
    if [ -f "$plist" ]; then
        current="$(/usr/libexec/PlistBuddy -c 'Print :WorkingDirectory' "$plist" 2>/dev/null || true)"
    fi
    if [ -n "$current" ] && [ "$current" != "$APP" ] && [ -e "$current/.git" ]; then
        die "this Mac already runs DayPaw from $current. Update it there with git pull."
    fi

    mkdir -p "$HOME_DIR"
    WORK="$(mktemp -d "$HOME_DIR/.new.XXXXXX")"
    trap 'rm -rf "$WORK"' EXIT
    say "Downloading DayPaw…"
    curl -fsSL --retry 2 -o "$WORK/daypaw.tar.gz" "$TARBALL" || die "the download failed. Check your connection and try again."
    mkdir "$WORK/app"
    tar -xzf "$WORK/daypaw.tar.gz" -C "$WORK/app" --strip-components 1 || die "the download is damaged. Try again."
    (cd "$WORK/app" && "$python" -m daypaw --version) || die "the downloaded copy doesn't run."

    # Swap in the new copy; keep the old one until the new one has started.
    rm -rf "$HOME_DIR/previous"
    if [ -d "$APP" ]; then mv "$APP" "$HOME_DIR/previous"; fi
    mv "$WORK/app" "$APP"
    if ! (cd "$APP" && "$python" -m daypaw install); then
        if [ -d "$HOME_DIR/previous" ]; then
            rm -rf "$APP"
            mv "$HOME_DIR/previous" "$APP"
            (cd "$APP" && "$python" -m daypaw install >/dev/null) || true
            die "the new version didn't start, so the old one is back."
        fi
        die "the recorder didn't start (see above)."
    fi
    rm -rf "$HOME_DIR/previous"
    say ""
    (cd "$APP" && "$python" -m daypaw setup) || true
}

main "$@"
