#!/bin/bash
# Delete GHCR image versions that no tag refers to any more.
#
# A tag pushed by buildx is an index. The platform image and its attestation
# are separate versions without a tag of their own, and the index points to
# them by digest. Those have to stay, or the tag can no longer be pulled.
#
# Set DRY_RUN=1 to list what would be deleted without deleting anything.

set -uo pipefail

PACKAGE_NAME="${1:-paper-pi}"
OWNER="${2:-palemoky}"
REPOSITORY=$(echo "${OWNER}/${PACKAGE_NAME}" | tr '[:upper:]' '[:lower:]')
DRY_RUN="${DRY_RUN:-0}"

MANIFEST_TYPES="application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json"

summary() {
  echo "$1"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    {
      echo "### 🧹 Untagged Images Cleanup"
      echo "$1"
    } >> "$GITHUB_STEP_SUMMARY"
  fi
}

# Cleanup is housekeeping: when in doubt, delete nothing and let the release pass
skip() {
  echo "::warning::Skipping untagged GHCR cleanup: $1"
  summary "⚠️ Skipped: $1"
  exit 0
}

echo "🧹 Cleaning up unreferenced GHCR images for ${REPOSITORY}..."

if gh api "/orgs/${OWNER}" >/dev/null 2>&1; then
  BASE_ENDPOINT="/orgs/${OWNER}/packages/container/${PACKAGE_NAME}/versions"
else
  BASE_ENDPOINT="/users/${OWNER}/packages/container/${PACKAGE_NAME}/versions"
fi

# One line per version: id, digest, comma-separated tags (empty when untagged)
VERSIONS=$(gh api --paginate \
  -H "Accept: application/vnd.github+json" \
  -H "X-GitHub-Api-Version: 2022-11-28" \
  "${BASE_ENDPOINT}?per_page=100" \
  --jq '.[] | [.id, .name, (.metadata.container.tags | join(","))] | @tsv') \
  || skip "could not list package versions"

# Pull token for the registry; a public package also hands one out anonymously
TOKEN_URL="https://ghcr.io/token?service=ghcr.io&scope=repository:${REPOSITORY}:pull"
TOKEN=$(curl -fsS -u "${OWNER}:${GH_TOKEN:-}" "$TOKEN_URL" 2>/dev/null | jq -er .token) \
  || TOKEN=$(curl -fsS "$TOKEN_URL" | jq -er .token) \
  || skip "could not get a registry token"

# Digests that a tagged index points to
REFERENCED=""
while IFS=$'\t' read -r _ digest tags; do
  [ -n "$tags" ] || continue
  children=$(curl -fsS \
    -H "Authorization: Bearer ${TOKEN}" \
    -H "Accept: ${MANIFEST_TYPES}" \
    "https://ghcr.io/v2/${REPOSITORY}/manifests/${digest}" | jq -er '[.manifests[]?.digest] | join("\n")') \
    || skip "could not read the manifest of ${tags} (${digest})"
  REFERENCED+="${children}"$'\n'
done <<< "$VERSIONS"

DELETED=0
FAILED=0
KEPT=0
while IFS=$'\t' read -r version_id digest tags; do
  [ -n "$version_id" ] && [ -z "$tags" ] || continue

  if grep -qxF "$digest" <<< "$REFERENCED"; then
    KEPT=$((KEPT + 1))
    continue
  fi

  if [ "$DRY_RUN" = "1" ]; then
    echo "• Would delete ${digest} (version ${version_id})"
    DELETED=$((DELETED + 1))
  elif gh api --method DELETE \
    -H "Accept: application/vnd.github+json" \
    -H "X-GitHub-Api-Version: 2022-11-28" \
    "${BASE_ENDPOINT}/${version_id}" >/dev/null 2>&1; then
    echo "✓ Deleted ${digest} (version ${version_id})"
    DELETED=$((DELETED + 1))
  else
    echo "✗ Failed to delete ${digest} (version ${version_id})"
    FAILED=$((FAILED + 1))
  fi
done <<< "$VERSIONS"

DELETED_LABEL="Deleted"
[ "$DRY_RUN" = "1" ] && DELETED_LABEL="Would delete (dry run)"
summary "- **${DELETED_LABEL}**: ${DELETED}
- **Kept (part of a tagged image)**: ${KEPT}
- **Failed**: ${FAILED}"
