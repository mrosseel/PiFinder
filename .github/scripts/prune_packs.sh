#!/usr/bin/env bash
# Delete the objects in the pack cache (ADR 0040) that no kept data pack uses.
#
# A kept pack is a data pack of a source that the run names: a PR, a branch or
# a tag. The script keeps the narinfo and the NAR file of each kept pack and of
# each shard of it. It deletes all other narinfo and NAR files. It never
# deletes other objects, such as nix-cache-info.
#
# Usage:
#   prune_packs.sh --plan DELETE_LIST SOURCE...   list the objects to delete
#   prune_packs.sh --delete DELETE_LIST           delete the listed objects
#
# --plan evaluates each source flake in pure mode and reads the public bucket.
# It needs no credentials. When a source has no data packs or does not
# evaluate, the run stops and deletes nothing.
# --delete never evaluates flake code. It needs AWS credentials with
# s3:DeleteObject on the bucket, and it accepts only narinfo and NAR names.
set -euo pipefail

# The same bucket as pifinder.packCache in nixos/packs.nix.
BUCKET="pifinder-packs"
REGION="us-west-1"
CACHE_URL="https://${BUCKET}.s3.${REGION}.amazonaws.com"
NIX_SAFE_OPTS=(
  --option sandbox true
  --option accept-flake-config false
)
KEY_RE='^([0-9a-z]{32}\.narinfo|nar/[0-9a-z]{52}\.nar(\.[a-z0-9]+)?)$'

summary() {
  echo "$*"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    echo "$*" >> "$GITHUB_STEP_SUMMARY"
  fi
}

# The store path hashes of the packs of one source and of their shards.
source_hashes() {
  local flake
  # An absolute path, so that Nix does not read "sources/x" as a registry name.
  flake=$(realpath "$1")
  # shellcheck disable=SC2016 # a Nix expression, not a shell string
  nix eval "${NIX_SAFE_OPTS[@]}" --json "${flake}#dataPacks" --apply '
    packs: builtins.concatLists (map (n:
      let p = packs.${n}; in
      [ p.outPath ] ++ map (s: s.outPath) (builtins.attrValues (p.shards or { })))
      (builtins.attrNames packs))' \
    | jq -r '.[]' \
    | sed -nE 's|^/nix/store/([0-9a-z]{32})-.*$|\1|p'
}

# Each object in the bucket, as "<key> <size>". The bucket is public, so the
# list needs no credentials.
list_bucket() {
  local token="" page
  while :; do
    if [ -z "$token" ]; then
      page=$(curl -sfS -G "${CACHE_URL}/" --data-urlencode list-type=2)
    else
      page=$(curl -sfS -G "${CACHE_URL}/" --data-urlencode list-type=2 \
        --data-urlencode "continuation-token=${token}")
    fi
    echo "$page" | grep -oP '<Contents>.*?</Contents>' \
      | sed -E 's|.*<Key>([^<]+)</Key>.*<Size>([0-9]+)</Size>.*|\1 \2|'
    token=$(echo "$page" | grep -oP '(?<=<NextContinuationToken>)[^<]+' || true)
    [ -n "$token" ] || break
  done
}

plan() {
  local out="$1"
  shift
  if [ "$#" -eq 0 ]; then
    echo "no source to keep" >&2
    exit 1
  fi
  local work
  work=$(mktemp -d)
  trap 'rm -rf "$work"' RETURN

  : > "$work/hashes"
  local src n
  for src in "$@"; do
    if ! source_hashes "$src" > "$work/one"; then
      echo "cannot evaluate the data packs of ${src}" >&2
      exit 1
    fi
    n=$(wc -l < "$work/one")
    if [ "$n" -eq 0 ]; then
      echo "${src} has no data packs" >&2
      exit 1
    fi
    summary "- ${src}: ${n} pack and shard paths kept"
    cat "$work/one" >> "$work/hashes"
  done

  # Keep each narinfo, its NAR file and the narinfos it references.
  sort -u "$work/hashes" > "$work/todo"
  : > "$work/keep"
  : > "$work/seen"
  local hash info ref
  while [ -s "$work/todo" ]; do
    hash=$(head -n 1 "$work/todo")
    sed -i 1d "$work/todo"
    if grep -qx "$hash" "$work/seen"; then
      continue
    fi
    echo "$hash" >> "$work/seen"
    echo "${hash}.narinfo" >> "$work/keep"
    if ! info=$(curl -sf "${CACHE_URL}/${hash}.narinfo"); then
      continue # not uploaded yet
    fi
    echo "$info" | sed -n 's/^URL: //p' >> "$work/keep"
    for ref in $(echo "$info" | sed -n 's/^References: //p'); do
      echo "${ref%%-*}" >> "$work/todo"
    done
  done
  sort -u "$work/keep" -o "$work/keep"

  list_bucket > "$work/objects"
  local key size count=0 bytes=0
  : > "$work/delete"
  while read -r key size; do
    [[ "$key" =~ $KEY_RE ]] || continue
    grep -qxF "$key" "$work/keep" && continue
    echo "$key" >> "$work/delete"
    count=$((count + 1))
    bytes=$((bytes + size))
  done < "$work/objects"

  # Delete the narinfos first, so that no narinfo points to a deleted NAR.
  { grep '\.narinfo$' "$work/delete" || true; grep -v '\.narinfo$' "$work/delete" || true; } > "$out"
  summary ""
  summary "Objects in the bucket: $(wc -l < "$work/objects"). To delete: ${count} ($((bytes / 1024 / 1024)) MiB)."
  if [ "$count" -gt 0 ]; then
    summary ""
    summary '```'
    while read -r key; do summary "$key"; done < "$out"
    summary '```'
  fi
}

delete_objects() {
  local list="$1" key
  while read -r key; do
    if ! [[ "$key" =~ $KEY_RE ]]; then
      echo "invalid object name: ${key}" >&2
      exit 1
    fi
  done < "$list"
  while read -r key; do
    aws s3api delete-object --region "$REGION" --bucket "$BUCKET" --key "$key" > /dev/null
    echo "deleted ${key}"
  done < "$list"
}

case "${1:-}" in
  --plan)
    shift
    out="${1:?usage: prune_packs.sh --plan DELETE_LIST SOURCE...}"
    shift
    plan "$out" "$@"
    ;;
  --delete)
    delete_objects "${2:?usage: prune_packs.sh --delete DELETE_LIST}"
    ;;
  *)
    echo "usage: prune_packs.sh --plan DELETE_LIST SOURCE... | --delete DELETE_LIST" >&2
    exit 1
    ;;
esac
