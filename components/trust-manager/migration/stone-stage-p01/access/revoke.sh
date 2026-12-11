#!/usr/bin/env bash
# With no argument, reconcile expired grants. With a window UID, close only that window.
set -euo pipefail

name=trust-manager-tracking-cleanup-window
rbac=/apis/rbac.authorization.k8s.io/v1
ns=namespaces/cert-manager
flags=(--namespace=cert-manager --request-timeout=10s)
if [[ -n ${OC_CONTEXT:-} ]]; then flags+=(--context="$OC_CONTEXT" --server="${OC_SERVER:?}"); fi

read_object() {
  oc "${flags[@]}" get "$1/$name" --ignore-not-found -o "jsonpath=$2"
}

delete_uid() {
  local path=$1 uid=$2
  # A concurrent retry must never delete a later window's object with the same name.
  printf '{"apiVersion":"v1","kind":"DeleteOptions","preconditions":{"uid":"%s"}}' "$uid" |
    oc "${flags[@]}" delete --raw "$path/$name" -f - > /dev/null || return 1
  echo "Revoked $path/$name ($uid)"
}

binding_fields='{.metadata.uid}{"|"}{.metadata.labels.konflux-ci\.dev/window}'
record_fields='{.metadata.uid}{"|"}{.metadata.creationTimestamp}{"|"}{.data.expires}{"|"}{.metadata.deletionTimestamp}'
# Snapshot grants first. A binding created after this read belongs to a later pass.
local_grant=$(read_object rolebinding "$binding_fields")
global_grant=$(read_object clusterrolebinding "$binding_fields")
record=$(read_object configmap "$record_fields")
IFS='|' read -r window created expires deleting <<< "$record"
active=
if [[ -n $window && -z $deleting && $expires =~ ^[0-9]{1,10}$ ]]; then
  # Cap the window from API-server creation time even if the opener's clock is fast.
  now=$(date +%s)
  limit=$(( $(date -d "$created" +%s) + 900 ))
  if (( now < 10#$expires && now < limit )); then active=$window; fi
fi

closing=${1:-}
if [[ -z $closing && -z $local_grant && -z $global_grant ]]; then
  # An idle success confirms that the CronJob can revoke at both scopes.
  oc "${flags[@]}" auth can-i delete "rolebindings.rbac.authorization.k8s.io/$name" --quiet
  oc "${flags[@]}" auth can-i delete "clusterrolebindings.rbac.authorization.k8s.io/$name" --all-namespaces --quiet
  oc "${flags[@]}" auth can-i delete "configmaps/$name" --quiet
fi
failed=0
if [[ -n $window && ( $window == "$closing" || ( -z $closing && -z $active ) ) ]]; then
  delete_uid "/api/v1/$ns/configmaps" "$window" || failed=1
fi

revoke_binding() {
  local grant=$1 path=$2 kind=$3 uid owner
  [[ -n $grant ]] || return 0
  IFS='|' read -r uid owner <<< "$grant"
  if [[ -z $owner ]]; then
    echo "Unexpected unlabelled $kind/$name; investigate ownership." >&2
    return 1
  fi
  if [[ -n $closing ]]; then
    [[ $owner == "$closing" ]] || return 0
  else
    [[ $owner != "$active" ]] || return 0
  fi
  delete_uid "$path" "$uid" || return 1
  # Treat a finalizer holding the same grant as an overdue revocation.
  local current
  current=$(read_object "$kind" '{.metadata.uid}') || return 1
  [[ $current != "$uid" ]]
}

revoke_binding "$local_grant" "$rbac/$ns/rolebindings" rolebinding || failed=1
revoke_binding "$global_grant" "$rbac/clusterrolebindings" clusterrolebinding || failed=1
exit "$failed"
