#!/bin/sh
# Publish the web version to Cloudflare Pages (project "slowdreamer"), away from the guitar website so its
# traffic can never use up that site's Netlify credits (owner, 14 Dec 2026: "I don't want my website to go down").
# Needs a one-time "npx wrangler login". Uses no build minutes: the folder is uploaded as it is.
HERE="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${SD_CF_DIR:-$LOCALAPPDATA/SDBuild/cloudflare}"
rm -rf "$OUT" && mkdir -p "$OUT/site"
cp -r "$HERE/index.html" "$HERE/youtube.html" "$HERE/icon.png" "$HERE/css" "$HERE/js" "$HERE/models" "$HERE/fonts" \
      "$HERE/tools/cloudflare/_headers" "$OUT/site/"
cp -r "$HERE/tools/cloudflare/functions" "$OUT/"
cd "$OUT" && npx --yes wrangler@4 pages deploy site --project-name slowdreamer --branch main --commit-dirty=true
