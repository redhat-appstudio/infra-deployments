# Unified CI image for appstudio-operator-overlay-e2e-tests (install + e2e steps).
# Built on the fly by OpenShift CI; see openshift/release
# ci-operator/config/redhat-appstudio/infra-deployments/.
#
# - task-runner: oc, kubectl, jq, yq, git, skopeo, oras, buildah, … (bootstrap/preview)
# - ubi10/go-toolset @ digest: Go 1.27.4 for konflux-ci conformance (go test)

FROM registry.access.redhat.com/ubi10/go-toolset:1.27.4@sha256:0f96f84f0f01190e917e36448f3330727d50a7a7b0d7608ae38a3cc451a70108 AS go-toolset

FROM quay.io/konflux-ci/task-runner:4.1.0@sha256:bdcb5a1eef159c0d7553252f5b4f2214301ad47a84242db5a4120059a218bb11

USER 0

# Go toolchain (UBI10); task-runner runtime does not ship `go` on PATH.
COPY --from=go-toolset /usr/lib/golang /usr/lib/golang
COPY --from=go-toolset /usr/bin/go /usr/bin/go
COPY --from=go-toolset /usr/bin/gofmt /usr/bin/gofmt

ENV GOROOT=/usr/lib/golang
ENV PATH=/usr/lib/golang/bin:/usr/local/bin:/usr/bin:/sbin:/bin

USER 1000
