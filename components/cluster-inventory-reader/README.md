# cluster-inventory-reader

A read-only, cluster-wide ServiceAccount that lets automation (the mintmaker-query dashboard CI job)
list every Konflux `Component` and `Application` on a cluster without a personal login.

## What it can do

`ClusterRole/cluster-inventory-reader` has exactly one rule, bound by `ClusterRoleBinding/cluster-inventory-reader`
to `ServiceAccount/cluster-inventory-reader` in namespace `cluster-inventory-reader`:

| apiGroups | resources | verbs |
|---|---|---|
| `appstudio.redhat.com` | `applications`, `components` | `get`, `list` |

That is enough for `oc get components.appstudio.redhat.com -A -o json` and
`oc get applications.appstudio.redhat.com -A -o json`. It has no `watch`, no write verbs, no secrets,
pods or PipelineRuns. Do not extend it; create a separate role for a different consumer.

## Namespace

The namespace must **not** be labelled `konflux-ci.dev/type: tenant`. That label applies the tenant policies
and generates tenant bootstrap resources in it.

## Token

No token is stored in git or in the cluster. Mint one per cluster with the TokenRequest API, straight into the
clipboard so it is never printed, and paste it into the masked CI variable for that cluster:

```bash
oc -n cluster-inventory-reader create token cluster-inventory-reader --duration=8760h | pbcopy
```

- **Who can mint:** an identity allowed to `create` on `serviceaccounts/token` for this ServiceAccount, such as
  cluster-admin. This component does not grant that to anyone.
- **Expiry:** `8760h` (365 days) is the longest duration used in this repo. A shorter `--duration` works too.
  The CI job fails once the token expires, so track the renewal date. The API server may clamp the requested
  duration, so check the `exp` claim of the token you got.
- **Renew:** mint a new token and update the CI variable before the old one expires. The old token keeps
  working until it expires.
- **Revoke every issued token at once:** delete the ServiceAccount. Argo CD recreates it with a new UID, and
  tokens issued for the old one stop working.
- **Remove access entirely:** revert the PR that deployed the component to that cluster. Deleting the
  ClusterRoleBinding by hand is not durable, because `selfHeal` recreates it.

## Deployment

The component is deployed to a fixed list of clusters, set by the `nameNormalized` selector in each
`cluster-inventory-reader-appset.yaml` under `argo-cd-apps/overlays/`. It is not deployed to new clusters
automatically. Each ring has a directory per cluster under `rings/`.
