#!/bin/bash
# Prints the Homebrew formula for a released version: packaging/formula.sh 1.2.0 > ../homebrew-tap/Formula/daypaw.rb
set -euo pipefail
url="${2:-https://github.com/m-scudder/daypaw/archive/refs/tags/v$1.tar.gz}"
sha="$(curl -fsSL "$url" | shasum -a 256 | cut -d' ' -f1)"
sed -e "s|@URL@|$url|" -e "s|@SHA256@|$sha|" "$(dirname "$0")/daypaw.rb"
