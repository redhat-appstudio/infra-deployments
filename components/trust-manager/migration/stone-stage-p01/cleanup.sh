#!/usr/bin/env bash
set -euo pipefail

readonly app=trust-manager-stone-stage-p01
readonly mode="${CLEANUP_MODE:-dry-run}"
readonly tracking_path='{.metadata.annotations.argocd\.argoproj\.io/tracking-id}'
readonly tracking_pointer='/metadata/annotations/argocd.argoproj.io~1tracking-id'

fail() {
  printf '%s\n' "$*" >&2
  exit 1
}

cluster() {
  oc --namespace=cert-manager --request-timeout=10s "$@"
}

case "$mode" in
  dry-run|apply) ;;
  *) fail "Unsupported cleanup mode: ${mode}." ;;
esac

trust_manager=$(cluster get trustmanagers.operator.openshift.io cluster -o \
  "jsonpath={.status.conditions[?(@.type=='Ready')].status}{'|'}${tracking_path}")
[[ "$trust_manager" == "True|${app}:operator.openshift.io/TrustManager:cert-manager/cluster" ]] ||
  fail "Expected a Ready TrustManager/cluster tracked by ${app}."

resources=()
patches=()
while IFS='|' read -r resource tracking_suffix; do
  state=$(cluster get "$resource" --show-managed-fields -o \
    "jsonpath={.metadata.uid}{'|'}${tracking_path}{'|'}{.metadata.managedFields[*].manager}")
  IFS='|' read -r uid tracking managers <<< "$state"

  if [[ -z "$tracking" ]]; then
    printf '%s is already untracked.\n' "$resource"
    continue
  fi

  [[ "$uid" =~ ^[[:alnum:]-]+$ && "$tracking" == "${app}:${tracking_suffix}" ]] ||
    fail "Unexpected UID or tracking annotation on ${resource}."
  # The Helm-delivered aggregate role remains in place to preserve Bundle read access.
  if [[ "$resource" != clusterrole/trust-manager-cluster-view &&
    " $managers " != *" trust-manager-controller "* ]]; then
    fail "Operator management could not be verified on ${resource}."
  fi

  printf -v patch '[{"op":"test","path":"/metadata/uid","value":"%s"},{"op":"test","path":"%s","value":"%s"},{"op":"remove","path":"%s"}]' \
    "$uid" "$tracking_pointer" "$tracking" "$tracking_pointer"
  cluster patch "$resource" --type=json --patch "$patch" --dry-run=server -o name
  resources+=("$resource")
  patches+=("$patch")
done <<'RESOURCES'
role/trust-manager|rbac.authorization.k8s.io/Role:cert-manager/trust-manager
role/trust-manager:leaderelection|rbac.authorization.k8s.io/Role:cert-manager/trust-manager:leaderelection
rolebinding/trust-manager|rbac.authorization.k8s.io/RoleBinding:cert-manager/trust-manager
rolebinding/trust-manager:leaderelection|rbac.authorization.k8s.io/RoleBinding:cert-manager/trust-manager:leaderelection
clusterrole/trust-manager|rbac.authorization.k8s.io/ClusterRole:cert-manager/trust-manager
clusterrole/trust-manager-cluster-view|rbac.authorization.k8s.io/ClusterRole:cert-manager/trust-manager-cluster-view
clusterrolebinding/trust-manager|rbac.authorization.k8s.io/ClusterRoleBinding:cert-manager/trust-manager
validatingwebhookconfiguration/trust-manager|admissionregistration.k8s.io/ValidatingWebhookConfiguration:cert-manager/trust-manager
RESOURCES

printf 'Preflight passed for %s tracking annotations.\n' "${#resources[@]}"
if [[ "$mode" == dry-run ]]; then
  exit 0
fi

for index in "${!resources[@]}"; do
  cluster patch "${resources[index]}" --type=json --patch "${patches[index]}" -o name
done
