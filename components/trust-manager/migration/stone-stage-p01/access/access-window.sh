#!/usr/bin/env bash
# Run from the reviewed checkout using an Infra-approved identity.
set -euo pipefail

readonly server=https://api.stone-stage-p01.hpmt.p1.openshiftapps.com:6443
readonly account=cert-manager:trust-manager-tracking-cleanup
readonly role=trust-manager-tracking-cleanup-window
readonly policy=p01-trust-manager-tracking-cleanup.konflux-ci.dev
directory=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
context=$(oc config current-context)
if [[ $(oc --context="$context" config view --minify -o jsonpath='{.clusters[0].cluster.server}') != "$server" ]]; then
  echo 'Select the stone-stage-p01 context before opening the cleanup window.' >&2
  exit 1
fi

cluster() {
  oc --context="$context" --server="$server" --namespace=cert-manager --request-timeout=10s "$@"
}

# Compare complete specs, independent of YAML ordering and Kubernetes bookkeeping.
specs='select(length == 2 and all(.[]; .metadata.deletionTimestamp == null))
       | map({kind, name: .metadata.name, spec}) | sort_by(.kind)'
expected=$(cluster create --dry-run=client -f "$directory/policy.yaml" -o json | jq -sceS "$specs")
live=$(cluster get -f "$directory/policy.yaml" -o json | jq -ceS ".items | $specs")
if [[ $expected != "$live" ]]; then
  echo 'The P01 policy or binding differs from the reviewed manifest. No access window was opened.' >&2
  exit 1
fi

if output=$(cluster --as="system:serviceaccount:$account" annotate validatingwebhookconfiguration/trust-manager \
  konflux-ci.dev/cleanup-probe=true --overwrite --dry-run=server 2>&1); then
  echo 'The admission probe was accepted. No access window was opened.' >&2
  exit 1
fi
if [[ $output != *"ValidatingAdmissionPolicy '$policy' with binding '$policy' denied request"* ||
      $output != *'Remove only the expected P01 Argo CD tracking annotation.'* ]]; then
  printf 'The expected policy denial was not observed: %s\n' "$output" >&2
  exit 1
fi

# The revocation script reads each UID and uses it as a delete precondition.
for verb in get delete; do
  cluster auth can-i "$verb" "rolebindings.rbac.authorization.k8s.io/$role" --quiet
  if ! cluster auth can-i "$verb" "clusterrolebindings.rbac.authorization.k8s.io/$role" --all-namespaces --quiet; then
    echo "Missing cluster-scoped $verb on ClusterRoleBinding/$role. No access window was opened." >&2
    exit 1
  fi
  cluster auth can-i "$verb" "configmaps/$role" --quiet
done

revoker=$(cluster get cronjob/trust-manager-tracking-expiry -o json)
last_success=$(jq -er 'select(.spec.suspend != true and .metadata.deletionTimestamp == null)
                       | .status.lastSuccessfulTime' <<< "$revoker")
age=$(( $(date +%s) - $(date -d "$last_success" +%s) ))
if (( age < 0 || age > 120 )); then
  echo 'The expiry CronJob needs a successful run in the last two minutes.' >&2
  exit 1
fi

# An immutable, exclusively created record serializes windows and survives client loss.
deadline=$(( $(date +%s) + 900 ))
window=$(cluster create configmap "$role" --from-literal="expires=$deadline" \
  --from-literal="roleBinding=cert-manager/$role" --from-literal="clusterRoleBinding=$role" \
  --dry-run=client -o json | jq '.immutable = true' | cluster create -f - -o jsonpath='{.metadata.uid}')
[[ -n $window ]]

timer=
close_window() {
  local status=$?
  trap - EXIT
  trap '' HUP INT TERM
  if [[ -n $timer ]]; then kill "$timer" 2>/dev/null || true; fi
  if ! OC_CONTEXT="$context" OC_SERVER="$server" bash "$directory/revoke.sh" "$window"; then
    echo 'Immediate revocation failed. The independent expiry CronJob will retry.' >&2
    status=1
  fi
  exit "$status"
}
trap close_window EXIT
trap 'exit 1' HUP TERM
trap 'exit 0' INT

for kind in rolebinding clusterrolebinding; do
  [[ $(cluster get configmap "$role" -o jsonpath='{.metadata.uid}') == "$window" ]]
  (( $(date +%s) < deadline ))
  if [[ $kind == rolebinding ]]; then ref=--role; else ref=--clusterrole; fi
  cluster create "$kind" "$role" "$ref=$role" --serviceaccount="$account" --dry-run=client -o json |
    jq --arg window "$window" '.metadata.labels["konflux-ci.dev/window"] = $window' | cluster create -f -
done
remaining=$(( deadline - $(date +%s) ))
(( remaining > 0 ))
echo "P01 cleanup access is open until $(date -u -d "@$deadline" +%FT%TZ). Ctrl+C closes it early."
sleep "$remaining" &
timer=$!
wait "$timer"
