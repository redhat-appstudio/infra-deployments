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
   at `staging/platform/terraform/generated/<hub-name>/<spoke-name>/multikueue-kubeconfig`,
   under the `kubeconfig` property.
2. Copy an existing spoke's [Kueue kustomization](rings/ring-1/kflux-spoke-stg-01a/kustomization.yaml)
   and the entire [Pipeline Service overlay directory](../pipeline-service/rings/ring-1/kflux-spoke-stg-01a),
   including its `patches/` directory, into the corresponding directories for the new spoke.
   In `patches/tekton-results-db-es-key-patch.yaml` and `patches/tekton-results-s3-es-key-patch.yaml`,
   update the hub and spoke names in both Vault keys to match the selected hub and new spoke.
   Configure the spoke's [Chains and Pipelines as Code Vault references](../pipeline-service/rings/ring-1/base/spoke/kustomization.yaml)
   in its Pipeline Service overlay as needed.
3. In the selected hub's `rings/ring-1/<hub-name>/multikueue/` directory, copy an existing
   [spoke component](rings/ring-1/kflux-hub-stg-01/multikueue/k-components/kflux-spoke-stg-01a/kustomization.yaml)
   into `k-components/<spoke-name>/` and change its `name=` literal.
   Add the new directory to the component list in that hub's `multikueue/kustomization.yaml`.
   Kustomize uses the spoke name for the cluster registration, credential reference and membership list.

The `kflux-hub-stg-01` dispatch queue has a quota of 280 PipelineRuns. Its two spokes each
start with [140 PipelineRun slots and 140 tokens](rings/ring-1/base/spoke/kustomization.yaml).
Adding a spoke shares its hub's existing dispatch budget. Tenant namespaces and LocalQueues are provisioned separately.
