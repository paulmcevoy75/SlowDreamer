#!/bin/sh
# Copy the web version into the guitar website (paulmcevoyguitars.com/apps/slowdreamer/).
# Then commit and push the website repository; Netlify publishes it in a minute or two.
SITE="${1:-/c/Users/paulm/OneDrive/Documents/GitHub/guitarwebsite}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$SITE/apps/slowdreamer"
rm -rf "$DEST" && mkdir -p "$DEST"
cp -r "$HERE/index.html" "$HERE/icon.png" "$HERE/css" "$HERE/js" "$HERE/models" "$HERE/fonts" "$DEST/"
# The YouTube window is a page of its own outside apps/slowdreamer/, as YouTube's player can't load under the
# app's cross-origin headers (needed for fast splitting); it uses the app's own CSS and script.
YT="$SITE/apps/slowdreamer-youtube"
rm -rf "$YT" && mkdir -p "$YT" && cp "$HERE/youtube.html" "$YT/index.html"
echo "Copied to $DEST and $YT"
