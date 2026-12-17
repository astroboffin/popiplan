#!/bin/bash
# Make the overview diagram and the PDF versions of README.md and DEVELOPER.md.
#
#   docs/make.sh
#
# Run it after changing README.md, DEVELOPER.md or docs/architecture.py, and commit the
# results with the change. Needs pandoc and Google Chrome or Chromium.
set -euo pipefail
cd "$(dirname "$0")/.."

.venv/bin/python docs/architecture.py docs/architecture.svg
echo docs/architecture.svg

chrome=$(command -v google-chrome || command -v chromium || command -v chromium-browser)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for name in README DEVELOPER; do
    sed "s|@FOOT@|fors-atlas, $name.md, $(date +%F)|" docs/pdf.css > "$tmp/pdf.css"
    # pandoc's own Markdown reader: its GitHub reader stops on these files (pandoc 2.9)
    pandoc -f markdown-smart+pipe_tables+backtick_code_blocks+autolink_bare_uris+lists_without_preceding_blankline \
        -t html5 -s --self-contained --metadata pagetitle="fors-atlas $name" -c "$tmp/pdf.css" \
        "$name.md" -o "$tmp/$name.html"
    "$chrome" --headless=new --disable-gpu --no-first-run --no-pdf-header-footer \
        --user-data-dir="$tmp/profile" --print-to-pdf="docs/$name.pdf" "file://$tmp/$name.html" > /dev/null 2>&1
    echo "docs/$name.pdf"
done
