# External Secrets Operator (ESO)

## Promotions

The ESO component in this repo has been onboarded to the automated ring deployment process using [Kargo](https://kargo-api-kargo.apps.rosa.kflux-c-prd-i01.7hyu.p3.openshiftapps.com/); it is located in the [kargo-konflux-infrastructure project](https://github.com/redhat-appstudio/infra-common-deployments/tree/main/components/kargo/internal-production/projects/kargo-konflux-infrastructure). However, promotions to ring 1 (staging clusters) must be periodically checked (until [KFLUXDP-1471](https://redhat.atlassian.net/browse/KFLUXDP-1471) is implemented) since Kargo is configured to fail promotions where the upstream ESO version in the hermetically built Konflux image does not match the appVersion in the `base/external-secrets/Chart.yaml` file in the infra-deployments GitHub repo. This means that every upgrade to the upstream ESO version will require the user to change the appVersion in the chart, check the upstream release notes for any necessary chart/config changes, commit and push those changes (if any) to a PR, and merge the PR for Kargo to then create a new freight with matching upstream ESO versions.

### Verifying ESO Promotions

1. Navigate to the [Kargo UI](https://kargo-api-kargo.apps.rosa.kflux-c-prd-i01.7hyu.p3.openshiftapps.com/) and click on the 'kargo-konflux-infrastructure' project.
2. Select 'external-secrets-operator' from the dropdown menu and click on the three lines on the 'ring-1-external-secrets-operator' stage.
3. If the latest promotion has a failed status 'a red exclamation point', click on the 'Name' link of the latest promotion and scroll down to the 'Metadata' section.
4. If the Metadata section has a 'chartImageVersionMismatch' field with a value of "yes", take note of the image ESO version in the error message for the 'validate-chart-matches-image' step and complete the steps in the [Human Promotion Process](#human-promotion-process) section.

### Human Promotion Process

1. Navigate to the [upstream external secrets repo's release pages](https://github.com/external-secrets/external-secrets/releases) and find the release notes for the new ESO version found in step 4 of the [Verifying ESO Promotions](#verifying-eso-promotions) section.
2. Determine if, and what, changes need to be made to the [external-secrets-operator charts](../external-secrets-operator/base/external-secrets/).
3. Locally checkout a new branch of the infra-deployments repository.
4. Update the `appVersion` and `version` fields of the `components/external-secrets-operator/base/external-secrets/Chart.yaml` file to the new ESO version (in v#.#.# format and #.#.# format, respectively).
5. Make, commit, and push the appropriate changes to the `components/external-secrets-operator/base/external-secrets/` folder of the branch.
6. Have another member of the Konflux infrastructure team review/approve the PR.
7. Once the PR has been merged, navigate back to the [kargo-konflux-infrastructure project](https://kargo-api-kargo.apps.rosa.kflux-c-prd-i01.7hyu.p3.openshiftapps.com/project/kargo-konflux-infrastructure) in Kargo and click on the 'Refresh' button for the 'external-secrets-operator' warehouse. Automatic promotions should resume.
