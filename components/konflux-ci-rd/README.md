# konflux-ci ring migration

Part 1 is skipped: there is no development deployment. Part 2 prepares
a staging ApplicationSet; the legacy staging directory is not currently
referenced by either staging ArgoCD overlay.

The new ApplicationSet preserves the existing opt-in cluster selector
`appstudio.redhat.com/konflux-ci: "true"`. It has no generic deployment-clusters
label, so staging k-components must not broaden its scope to all tenant clusters.
Eligible clusters registered in the staging ArgoCD instance use `ring-1/base`.
No staging cluster membership is asserted by this change. If none carries
the opt-in label, the ApplicationSet generates no Applications.

Automated sync remains disabled. Before enabling a staging deployment, confirm
the intended cluster registration and label, review the existing Vault paths
(including production paths inherited unchanged from the legacy staging
configuration), then manually sync and verify health. This is a new staging
deployment, not a transfer from an existing staging ApplicationSet.

There are no cluster-specific overrides yet; explicitly configured per-cluster
overlays can be added once staging membership is confirmed. Empty ring-0 and
empty-base directories are placeholders required by the migration SOP.

The legacy production AppSet and automated sync are unchanged: there is no
legacy staging ApplicationSet to disable or remove. Production migration is
out of scope.
