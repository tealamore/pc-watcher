#!/usr/bin/env bash
# The steps of addon.yml and addon-sign.yml that change GitHub releases.
set -euo pipefail

unsigned=pc-watcher-tabs-unsigned.zip
signed=pc-watcher-tabs.xpi

has_signed() {  # reads a release and says whether the signed file is in it
  jq -e --arg name "$signed" '[.assets[]?.name] | index($name) != null' > /dev/null
}

case "$1" in
  make)  # make TAG COMMIT
    # The README's links lead to the release marked as latest. Once there's a signed one, a newer
    # one takes its place only when it's signed too, so the link never stops working.
    latest=true
    if gh api "repos/$GH_REPO/releases/latest" 2> /dev/null | has_signed; then latest=false; fi
    gh release create "$2" "$unsigned" --target "$3" --title "Firefox add-on, build ${2#addon-}" \
      --notes "Made by GitHub from ${3:0:7}." --latest="$latest"
    ;;
  unsigned)  # prints tag=TAG and downloads the file, unless the newest release is signed
    newest=$(gh api "repos/$GH_REPO/releases?per_page=1" --jq '.[0] // empty')
    if [ -z "$newest" ] || has_signed <<< "$newest"; then exit 0; fi
    tag=$(jq -r .tag_name <<< "$newest")
    gh release download "$tag" --pattern "$unsigned" --clobber
    echo "tag=$tag"
    ;;
  signed)  # signed TAG
    gh release upload "$2" "$signed" --clobber
    gh release edit "$2" --latest
    ;;
  *)
    echo "unknown step: $1" >&2
    exit 1
    ;;
esac
