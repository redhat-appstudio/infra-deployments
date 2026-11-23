# Tekton Kueue ownership

The ring-1 staging hub and spokes share `base/multikueue` for `cluster-pipeline-queue`,
resource flavors, monitoring and RBAC. The hub reuses the queue definition for its
dispatch queue, `cluster-spoke-pipeline-queue`. The Pipelines Operator installs Tekton Kueue in
`openshift-pipelines` using the hub or spoke policy in `rings/ring-1/base/pipelines-operator/`.
The pipeline-service application applies that policy to its `TektonConfig`.

Kargo replaces the Kueue and pipeline-service ring snapshots during promotion.
The pilot clusters inherit Kueue resources and the Pipelines Operator catalog and
subscription from those snapshots. Kargo also updates `base/tekton-kueue/kustomization.yaml`
for clusters using the standalone scheduler. The hub owns its spoke registrations
in its cluster overlay, outside the promoted paths.

## Add a ring-1 staging spoke

1. Enroll the cluster in the staging ApplicationSets and provision its kubeconfig in Vault
   at `staging/platform/terraform/generated/kflux-hub-stg-01/<spoke name>/multikueue-kubeconfig`,
   under the `kubeconfig` property.
2. Copy an existing spoke's `rings/ring-1/<spoke name>/kustomization.yaml` in both
   [Kueue](rings/ring-1/kflux-spoke-stg-01a/kustomization.yaml) and
   [Pipeline Service](../pipeline-service/rings/ring-1/kflux-spoke-stg-01a/kustomization.yaml) into the new spoke's directory.
   Once credentials are available, override the [Vault references](../pipeline-service/rings/ring-1/base/spoke/kustomization.yaml) in the spoke's Pipeline Service overlay.
3. Copy the hub's [spoke component](rings/ring-1/kflux-hub-stg-01/multikueue/k-components/kflux-spoke-stg-01a/kustomization.yaml)
   into a sibling directory named for the new spoke and change its `name=` literal.
   Add the directory to the hub's [component list](rings/ring-1/kflux-hub-stg-01/multikueue/kustomization.yaml).
   Kustomize uses that name for the cluster registration, credential reference and membership list.

The hub's dispatch queue inherits the staging quota of 280 PipelineRuns. The two staging spokes
each start with [140 PipelineRun slots and 140 tokens](rings/ring-1/base/spoke/kustomization.yaml).
Adding a spoke shares the existing dispatch budget. Tenant namespaces and LocalQueues are provisioned separately.
