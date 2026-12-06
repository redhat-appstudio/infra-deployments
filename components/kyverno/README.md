# Kyverno

Ring-deployment layout for Kyverno, following the components standard
(directory-structure-migration SOP). Kyverno is a Helm-based component, so
per-cluster differences that cannot be expressed by patching a shared Helm
generator are reproduced via Tier-3 post-render patches.

## Layout

- `base/` — Tier 1: resources shared by every ring (the `konflux-kyverno`
  Namespace).
- `rings/empty-base/empty-base/` — placeholder overlay the ApplicationSet
  references before k-components populate the real cluster list.
- `rings/ring-0/base/` — Ring 0 (development): Helm generator, values, image
  overrides and the migrate-resources Job patch. Contains a `base-snapshot/`
  copy of Tier 1 so `kustomize build` stays self-contained per ring.
- `rings/ring-0/chainsaw/` — Ring 0 validation overlay used by the Chainsaw
  tests in CI. Sits inside ring 0 so Kargo promotes its image tags and chart
  version together with `rings/ring-0/base/`, but it is **not** deployed by
  ArgoCD (the ApplicationSets pin `clusterDir` explicitly and never glob the
  ring directory). It carries its own `namespace.yaml` and tighter Helm values
  because CI builds it standalone into a kind cluster.
- `rings/ring-1/base/` — Ring 1 (staging): Contains a `base-snapshot/`
  copy of Tier 1 so `kustomize build` stays self-contained per ring. 
  Helm generator, values, image overrides and resource patches are located
  at the cluster level (Tier 3).

Rings 2-4 (production) follow the same layout as ring 1.

## Notes

- Ring 0 = development.
- `rings/ring-0/chainsaw/` holds validation tests and is **not** deployed via
  ArgoCD. Build it with
  `kustomize build --enable-helm components/kyverno/rings/ring-0/chainsaw`.
- Rendered output is kept byte-identical to the pre-migration
  `components/kyverno/` overlays (aside from the additively-managed Namespace,
  which `CreateNamespace=true` already guarantees).
