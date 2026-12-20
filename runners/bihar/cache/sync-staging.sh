#!/usr/bin/env bash
# Drain recorded staging digests to GHCR (ci#14, docs/local-cache-bihar.md §4).
# Record file: $RECORDS_DIR/pending/<id>.json with
#   {"repo":"tuna-os/foo","digest":"sha256:...","tag":"latest","identity":"<cosign cert identity regexp>","issuer":"<oidc issuer>","recorded_at":<epoch>}
# Only recorded digests are copied; stray staging content is never synced.
# Success moves the record to done/. Any failure alerts; stale (>MAX_AGE_HOURS)
# pending records alert even when nothing failed this run.
set -euo pipefail
: "${STAGING_HOST:?}" "${RECORDS_DIR:?}" "${STAGING_USER:?}" "${STAGING_PASS:?}" "${GHCR_USER:?}" "${GHCR_TOKEN:?}"
MAX_AGE_HOURS=${MAX_AGE_HOURS:-6}
BWLIMIT=${BWLIMIT:-}   # reserved: peak-hour cap applied via tc/CronJob schedule
mkdir -p "$RECORDS_DIR/pending" "$RECORDS_DIR/done"
fails=0
export DOCKER_CONFIG=${DOCKER_CONFIG:-/tmp/docker}
mkdir -p "$DOCKER_CONFIG"
# cosign has no cert-dir option: staging cosign calls get a bundle of system roots + staging CA
# via SSL_CERT_FILE (scoped per command so ghcr.io/Sigstore calls keep the default roots).
STAGING_BUNDLE=${STAGING_BUNDLE:-/tmp/staging-ca-bundle.crt}
for sys in /etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt; do
  [[ -r $sys ]] && { cat "$sys" /etc/staging-ca/ca.crt > "$STAGING_BUNDLE"; break; }
done
[[ -s $STAGING_BUNDLE ]] || cat /etc/staging-ca/ca.crt > "$STAGING_BUNDLE"
echo "$STAGING_PASS" | SSL_CERT_FILE=$STAGING_BUNDLE cosign login "$STAGING_HOST" -u "$STAGING_USER" --password-stdin >/dev/null
echo "$GHCR_TOKEN" | cosign login ghcr.io -u "$GHCR_USER" --password-stdin >/dev/null

alert() {
  echo "::error::staging-sync: $*" >&2
  if [[ -n "${ALERT_WEBHOOK:-}" ]]; then
    curl -fsS -m 20 -H 'Content-Type: application/json' \
      -d "$(jq -nc --arg t "tuna-ci staging-sync: $*" '{text:$t}')" "$ALERT_WEBHOOK" || true
  fi
}

shopt -s nullglob
for rec in "$RECORDS_DIR"/pending/*.json; do
  # Malformed records must alert and not abort the run (set -e is off inside `if !`).
  if ! { repo=$(jq -er .repo "$rec") && digest=$(jq -er .digest "$rec") && tag=$(jq -er .tag "$rec") &&
         identity=$(jq -er .identity "$rec") && issuer=$(jq -er .issuer "$rec"); }; then
    alert "malformed record $rec"; fails=$((fails+1)); continue
  fi
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { alert "bad digest in $rec"; fails=$((fails+1)); continue; }
  src="$STAGING_HOST/staging/$repo@$digest"
  dst="ghcr.io/$repo@$digest"
  echo "sync $repo@$digest -> ghcr.io (tag $tag)"
  if ! {
    # Signature must exist and verify in staging before anything leaves.
    SSL_CERT_FILE=$STAGING_BUNDLE cosign verify --certificate-identity-regexp "$identity" --certificate-oidc-issuer "$issuer" \
      "$src" >/dev/null &&
    # Image blobs by digest: only blobs GHCR lacks cross the bridge.
    skopeo copy --all --retry-times 3 --src-creds "$STAGING_USER:$STAGING_PASS" \
      --src-cert-dir /etc/staging-ca --dest-creds "$GHCR_USER:$GHCR_TOKEN" \
      "docker://$src" "docker://$dst" &&
    # OCI 1.1 referrers (bundles/attestations) do not follow skopeo: copy them explicitly.
    oras copy --recursive --from-username "$STAGING_USER" --from-password "$STAGING_PASS" \
      --from-ca-file /etc/staging-ca/ca.crt --to-username "$GHCR_USER" --to-password "$GHCR_TOKEN" \
      "$src" "ghcr.io/$repo@$digest" &&
    # Legacy cosign signatures/attestations are tags (sha256-<hex>.sig/.att), not referrers:
    # copy them explicitly when present so the GHCR verify below works either way.
    ( for suf in sig att; do
      t="sha256-${digest#sha256:}.$suf"
      if skopeo inspect --raw --cert-dir /etc/staging-ca --creds "$STAGING_USER:$STAGING_PASS" "docker://$STAGING_HOST/staging/$repo:$t" >/dev/null 2>&1; then
        skopeo copy --all --retry-times 3 --src-creds "$STAGING_USER:$STAGING_PASS" \
          --src-cert-dir /etc/staging-ca --dest-creds "$GHCR_USER:$GHCR_TOKEN" \
          "docker://$STAGING_HOST/staging/$repo:$t" "docker://ghcr.io/$repo:$t" || exit 1
      fi
    done ) &&
    # GHCR digest must equal the recorded one and the signature must verify there.
    [[ "$(skopeo inspect --raw --creds "$GHCR_USER:$GHCR_TOKEN" "docker://$dst" | sha256sum | cut -d' ' -f1)" == "${digest#sha256:}" ]] &&
    cosign verify --certificate-identity-regexp "$identity" --certificate-oidc-issuer "$issuer" \
      "$dst" >/dev/null &&
    # Tag only after everything verified.
    skopeo copy --all --src-creds "$GHCR_USER:$GHCR_TOKEN" --dest-creds "$GHCR_USER:$GHCR_TOKEN" \
      "docker://$dst" "docker://ghcr.io/$repo:$tag"
  }; then
    alert "failed $repo@$digest (record $(basename "$rec"))"
    fails=$((fails+1))
    continue
  fi
  mv "$rec" "$RECORDS_DIR/done/"
done

now=$(date +%s)
for rec in "$RECORDS_DIR"/pending/*.json; do
  if ! recorded_at=$(jq -er .recorded_at "$rec") || [[ ! $recorded_at =~ ^[0-9]+$ ]]; then
    alert "malformed record $rec (recorded_at)"; fails=$((fails+1)); continue
  fi
  age=$(( (now - recorded_at) / 3600 ))
  if (( age >= MAX_AGE_HOURS )); then
    alert "staging age ${age}h >= ${MAX_AGE_HOURS}h, unpublished: $(basename "$rec")"
    fails=$((fails+1))
  fi
done
exit $(( fails > 0 ))
