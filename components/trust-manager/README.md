# trust-manager

Ring-deployment layout for [trust-manager](https://cert-manager.io/docs/trust/trust-manager/)
in the Konflux clusters, plus the runbook for moving a cluster from the Jetstack Helm
chart to the cert-manager Operator for Red Hat OpenShift.

## Layout

- `rings/empty-base/empty-base/` — placeholder the ApplicationSet points at until
  k-components populate the real cluster lists.
- `rings/ring-0/base/` — development: `TrustManager/cluster`
  (`operator.openshift.io/v1alpha1`), owned by the cert-manager Operator.
- `rings/ring-1/base/` — staging: `TrustManager/cluster`, same shape as ring 0.
- `rings/ring-2/base/`, `rings/ring-3/base/`, `rings/ring-4/base/` — production:
  `HelmChartInflationGenerator` for the Jetstack chart. These rings keep Helm until
  each one is individually promoted to the Operator.
- `rings/<ring>/<cluster>/` — per-cluster overlay that inherits `../base`.

The ApplicationSets are in `argo-cd-apps/overlays/rd-{dev,staging,production}/trust-manager/`.
`rd-dev` and `rd-staging` use `prune: false` + `preserveResourcesOnDeletion: true` so the
Helm-created resources survive the ownership handoff; `rd-production` still has `prune: true`
and must be flipped for a ring as part of its promotion.

## Ownership model

| Ring | Owner of `cert-manager/trust-manager` Deployment | Managed by |
|------|--------------------------------------------------|------------|
| ring-0 (development) | cert-manager Operator | `TrustManager/cluster` |
| ring-1 (staging) | cert-manager Operator | `TrustManager/cluster` |
| ring-2..4 (production) | Helm release | `HelmChartInflationGenerator` |

The Operator needs the TrustManager add-on enabled on its Subscription. It is currently set
for development and staging only (`UNSUPPORTED_ADDON_FEATURES=TrustManager=true` in
`components/cert-manager/development/operator.yaml` and
`components/cert-manager/staging/base/operator.yaml`); a production ring promotion must add it
to the production cert-manager overlay first.

## Helm to Operator handoff (existing clusters)

The Operator cannot adopt a Helm-installed Deployment: `Deployment.spec.selector` is immutable,
so it can only **create** the Deployment. The old Helm Deployment has to go first, and then the
Operator has to be poked into reconciling.

### Prerequisites

1. cert-manager Operator installed with `UNSUPPORTED_ADDON_FEATURES=TrustManager=true`.
2. The ArgoCD instance applying to the cluster (`system:serviceaccount:remote-argocd:remote-argocd`
   on the management cluster) can `create` and `patch` `trustmanagers.operator.openshift.io` at
   cluster scope. Without it the sync fails with
   `trustmanagers.operator.openshift.io is forbidden ... cannot create resource "trustmanagers"`.
3. The ApplicationSet for the environment is set to `prune: false` (already true for dev and
   staging) so the retained Helm resources are not pruned on the first sync.
4. The cluster overlay has been switched to the ring's `TrustManager/cluster` base.

### Steps

```bash
# 1. Remove the Helm-managed Deployment (immutable selector prevents adoption).
#    Keep the Service, ServiceAccount, RBAC, Issuer and Certificate — the Operator applies
#    the same objects and the existing Service selector already matches.
oc -n cert-manager delete deployment trust-manager

# 2. Force the Operator to reconcile. Deleting the pod is the supported way: the ReplicaSet
#    recreates it and controller-runtime re-lists and enqueues every TrustManager CR at startup.
oc -n cert-manager-operator delete pod -l name=cert-manager-operator

# 3. Verify the Operator created the Deployment and is healthy.
oc -n cert-manager get deploy trust-manager
oc -n cert-manager get endpoints trust-manager
oc -n cert-manager get trustmanager cluster \
  -o jsonpath='{range .status.conditions[*]}{.type}={.status} {.reason}{"\n"}{end}'

# 4. Untrack the retained Helm resources so ArgoCD stops reporting the app as OutOfSync.
#    Removes only the tracking annotation; nothing is deleted. TrustManager is not in the
#    kind lists, so the managed CR is untouched by construction.
APP=trust-manager-<cluster>   # ArgoCD Application name, e.g. trust-manager-stone-stg-rh01
PATCH='{"metadata":{"annotations":{"argocd.argoproj.io/tracking-id":null}}}'

for k in service serviceaccount role rolebinding issuer.cert-manager.io certificate.cert-manager.io; do
  oc -n cert-manager get "$k" -o json |
    jq -r --arg a "$APP" '.items[] | select((.metadata.annotations["argocd.argoproj.io/tracking-id"] // "") | startswith($a+":")) | .metadata.name' |
    xargs -r -n1 oc -n cert-manager patch "$k" --type=merge -p "$PATCH"
done

for k in clusterrole clusterrolebinding validatingwebhookconfiguration; do
  oc get "$k" -o json |
    jq -r --arg a "$APP" '.items[] | select((.metadata.annotations["argocd.argoproj.io/tracking-id"] // "") | startswith($a+":")) | .metadata.name' |
    xargs -r -n1 oc patch "$k" --type=merge -p "$PATCH"
done

# 5. Confirm Bundles still sync.
oc get bundles.trust.cert-manager.io -A \
  -o custom-columns='NS:.metadata.namespace,NAME:.metadata.name,SYNCED:.status.conditions[?(@.type=="Synced")].status'
```

On a staging cluster the 13 retained resources are: `Service/trust-manager`,
`Service/trust-manager-metrics`, `ServiceAccount/trust-manager`, `Role/trust-manager`,
`Role/trust-manager:leaderelection`, `RoleBinding/trust-manager`,
`RoleBinding/trust-manager:leaderelection`, `Issuer/trust-manager`, `Certificate/trust-manager`,
`ClusterRole/trust-manager`, `ClusterRole/trust-manager-cluster-view`,
`ClusterRoleBinding/trust-manager` and `ValidatingWebhookConfiguration/trust-manager`. All of
them are also managed by the Operator's field manager (`trust-manager-controller`), so
untracking them leaves them Operator-owned rather than orphaned.

### Known failure modes

**`oc rollout restart` does not restart the Operator.** OLM owns the operator Deployment's pod
template (it comes from the CSV `spec.install.spec.deployments[0]`), so it reverts the
`restartedAt` annotation: a new ReplicaSet is created and immediately scaled to 0, the old pod
keeps running, and `rollout status` still reports success. Delete the pod instead.

**Deleting the Deployment alone is not enough.** The Operator records the selector conflict as

```
Degraded=True reason=Failed
  reconciliation failed with irrecoverable error not retrying: failed to apply deployment
  "cert-manager/trust-manager": ... spec.selector: ... field is immutable
```

It does not requeue that failure: the only trigger for the next attempt is the controller's
periodic resync or an update to the `TrustManager` CR. It also does not watch the Deployment it
failed to adopt (the Helm one carries no owner reference to the Operator), so deleting the
Deployment produces no event at all. Without step 2 the Deployment is not recreated and the stale
`Degraded` condition persists.

**`OutOfSync` for the retained Helm resources.** With annotation-based tracking and
`prune: false`, ArgoCD keeps claiming the resources the new manifests no longer contain. Every
migrated cluster stays `OutOfSync` until their `argocd.argoproj.io/tracking-id` annotations are
removed (step 4). After the next refresh the app's resource tree contains only
`TrustManager/cluster`.

### Verification checklist

- `deploy/trust-manager` is `1/1` with selector `app: cert-manager-trust-manager`.
- Both Services (`trust-manager`, `trust-manager-metrics`) have endpoints.
- `TrustManager/cluster`: `Ready=True`, `Degraded=False`.
- `Bundle` objects report `Synced=True`.
- The ArgoCD Application is `Synced` / `Healthy` and manages only `TrustManager/cluster`.

## Rolling back to Helm

Not exercised yet. It is the mirror image of the handoff: revert the overlay to the ring's Helm
generator, disable the TrustManager add-on on the Subscription and delete the Operator-created
Deployment so Helm can create its own (same immutable selector constraint). The sync re-adds
`argocd.argoproj.io/tracking-id` to the resources it applies.
