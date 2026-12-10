#!/usr/bin/env bash
#
# Post a per-component changelog comment on pull requests that bump the
# OpenShift Pipelines operator index image (spec.image in
# components/pipeline-service/base/catalogsource.yaml) or change image
# overrides in components/pipeline-service/base/subscription.yaml.
#
# Catalog inspection and image-to-git-SHA resolution are done by the
# osp_index_info CLI maintained by the OpenShift Pipelines team at
# https://github.com/openshift-pipelines/tekshift-team-automation
# (it requires podman). This script is only glue: extract the old and new
# image refs from git, run the tool, format its JSON as markdown, and
# upsert a pull request comment identified by a permanent HTML marker.
#
# Only the components named in COMPONENT_FILTER get per-component sections;
# every other component change is summarized in a single note.
#
# Beyond bash and coreutils this needs git, jq, yq (mikefarah/yq v4) and
# gh in PATH; all are preinstalled on GitHub-hosted runners.
#
# Required environment:
#   OSP_INDEX_INFO            path to osp_index_info/main.py
#   GITHUB_REPOSITORY         "owner/repo" of the pull request
#   PR_NUMBER                 pull request number
#   GH_TOKEN or GITHUB_TOKEN  token with pull-requests: write
#
# Optional environment:
#   DRY_RUN=1      print the comment to stdout instead of posting it
#   OUTPUT_DIR     where to write osp-changelog.json and comment.md
#                  (default: a fresh temp directory)
#   CHANGELOG_JSON path to an existing osp_index_info "show-heads" JSON
#                  file; skips invoking the tool (testing affordance)
#   BASE_REF       git ref to compare against (default: origin/main)
#
# Exits 0 without posting when no image-related changes are detected.
# Can be run from anywhere inside the repository checkout.

set -euo pipefail

CATALOGSOURCE="${CATALOGSOURCE:-components/pipeline-service/base/catalogsource.yaml}"
SUBSCRIPTION="${SUBSCRIPTION:-components/pipeline-service/base/subscription.yaml}"
BASE_REF="${BASE_REF:-origin/main}"
MARKER="<!-- pipeline-service-changelog-comment -->"
# The GitHub compare API returns at most 250 commits; beyond that the
# commit list is incomplete and the comment must say so.
COMMIT_MAX_FROM_COMPARE=250
# Only these components get a per-component changelog section (osp_index_info
# keys its changes map by upstream git repo, so the list uses those keys):
# pipelines-as-code -> openshift-pipelines/pipelines-as-code,
# tekton-chains -> tektoncd/chains, tekton-operator -> tektoncd/operator,
# tekton-pipelines -> tektoncd/pipeline, tekton-pruner -> tektoncd/pruner,
# tekton-results -> tektoncd/results. Changes to any other component in the
# index are aggregated into a single "not shown" note at the end of the
# comment so the delta is never silently hidden.
# tektoncd/pipelines-as-code does not match anything in the currently pinned
# osp_index_info (PAC is keyed as openshift-pipelines/pipelines-as-code there);
# it is kept as an alias in case upstream re-keys the repo.
COMPONENT_FILTER="${COMPONENT_FILTER:-openshift-pipelines/pipelines-as-code tektoncd/chains tektoncd/operator tektoncd/pipeline tektoncd/pipelines-as-code tektoncd/pruner tektoncd/results}"

log() { echo "[pipeline-service-changelog] $*" >&2; }
die() { log "ERROR: $*"; exit 1; }

cd "$(git rev-parse --show-toplevel 2>/dev/null)" \
    || die "not inside a git repository"

OUTPUT_DIR="${OUTPUT_DIR:-$(mktemp -d)}"
mkdir -p "$OUTPUT_DIR"
COMMENT_FILE="$OUTPUT_DIR/comment.md"
CHANGELOG_JSON="${CHANGELOG_JSON:-$OUTPUT_DIR/osp-changelog.json}"

extract_subscription_overrides() {
    # Print the image-override-relevant entries of a Subscription manifest
    # on stdin as YAML: RELATED_IMAGE_* env entries (name and value) and
    # any container image fields under spec.config. Comparing this
    # extraction between the base and head versions catches added, removed
    # and re-pointed overrides regardless of YAML shape. An empty result
    # produces no output.
    yq eval '
        (
            [.spec.config.env // [] | .[]
                | select((.name // "") | test("^RELATED_IMAGE_"))
                | {"name": .name, "value": .value}]
            +
            [.spec.config.containers // [] | .[]
                | select(has("image"))
                | {"name": .name, "image": .image}]
        ) | select(length > 0)' -
}

image_ref_ok() {
    # Image refs come from pull-request-controlled YAML and end up in
    # podman arguments and the comment body; only well-formed references
    # are accepted.
    [[ "$1" =~ ^[a-zA-Z0-9][a-zA-Z0-9._/:-]*(@sha256:[0-9a-f]{64})?$ ]]
}

sha_ok() {
    [[ "$1" =~ ^[0-9a-f]{40}$ ]]
}

listed_component() {
    # Succeed when $1 — an osp_index_info changes key, i.e. an upstream git
    # repo like "tektoncd/pipeline" — is listed in COMPONENT_FILTER.
    local entry
    for entry in $COMPONENT_FILTER; do
        if [[ "$1" == "$entry" ]]; then
            return 0
        fi
    done
    return 1
}

short_ref() {
    # Shorten a digest-pinned image reference for display:
    # "quay.io/org/repo@sha256:abcdef..." -> "repo@sha256:abcdef0123..."
    local ref="$1" repo digest
    repo="${ref%%@*}"
    repo="${repo##*/}"
    if [[ "$ref" == *"@"* ]]; then
        digest="${ref##*@}"
        printf '%s@%s...' "$repo" "${digest:0:15}"
    else
        printf '%s' "$repo"
    fi
}

# ---------------------------------------------------------------------------
# Stage 1: extract the old and new image refs and decide whether anything
# image-related changed in this pull request.
# ---------------------------------------------------------------------------

base_commit=$(git merge-base HEAD "$BASE_REF") || die "could not compute merge-base with $BASE_REF"

[[ -f "$CATALOGSOURCE" ]] || die "$CATALOGSOURCE not found in the working tree"
[[ -f "$SUBSCRIPTION" ]] || die "$SUBSCRIPTION not found in the working tree"

old_image=$(git show "$base_commit:$CATALOGSOURCE" 2>/dev/null | yq '.spec.image' || true)
new_image=$(yq '.spec.image' < "$CATALOGSOURCE" || true)
channel=$(yq '.spec.channel' < "$SUBSCRIPTION" || true)

[[ -n "$old_image" ]] || die "could not read spec.image from $CATALOGSOURCE at $base_commit"
[[ -n "$new_image" ]] || die "could not read spec.image from $CATALOGSOURCE in the working tree"
image_ref_ok "$old_image" || die "invalid old index image reference: $old_image"
image_ref_ok "$new_image" || die "invalid new index image reference: $new_image"
[[ -n "$channel" ]] || die "could not read spec.channel from $SUBSCRIPTION"
[[ "$channel" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]] || die "invalid subscription channel: $channel"

# osp_index_info selects bundles by name prefix
# (openshift-pipelines-operator-rh.<prefix>) and its --channel flag accepts
# that prefix. Subscription channels are named pipelines-<x.y> while bundle
# versions in that line are v<x.y>.<z>, so the channel without its
# "pipelines-" prefix is the bundle prefix.
bundle_prefix="v${channel#pipelines-}"

old_overrides=$(git show "$base_commit:$SUBSCRIPTION" 2>/dev/null | extract_subscription_overrides || true)
new_overrides=$(extract_subscription_overrides < "$SUBSCRIPTION" || true)

overrides_changed=false
if [[ "$old_overrides" != "$new_overrides" ]]; then
    overrides_changed=true
fi

index_changed=false
if [[ "$old_image" != "$new_image" ]]; then
    index_changed=true
fi

if [[ "$index_changed" != true && "$overrides_changed" != true ]]; then
    log "no image changes in $CATALOGSOURCE or $SUBSCRIPTION; nothing to post"
    exit 0
fi

# ---------------------------------------------------------------------------
# Stage 2: run osp_index_info against the old and new index images. The
# tool pulls the catalogs and their component images with podman, resolves
# each image to an upstream git SHA, and prints JSON. "show-heads" avoids
# the tool's own unauthenticated GitHub API calls; commits are fetched
# below with an authenticated token instead.
# ---------------------------------------------------------------------------

if [[ -f "$CHANGELOG_JSON" ]]; then
    log "using existing $CHANGELOG_JSON; skipping osp_index_info"
elif [[ "$index_changed" != true ]]; then
    log "index image unchanged; skipping catalog comparison"
    CHANGELOG_JSON=""
else
    [[ -n "${OSP_INDEX_INFO:-}" || ! -f "$OSP_INDEX_INFO" ]] || die "OSP_INDEX_INFO must point at osp_index_info/main.py"
    log "comparing index images with osp_index_info (pulls images via podman; this takes a while)"
    log "Old index image: ${old_image}"
    log "New index image: ${new_image}"
    python3 "$OSP_INDEX_INFO" compare \
        "$old_image" "$new_image" show-heads \
        -c "$bundle_prefix" -o json > "$CHANGELOG_JSON"
fi

# ---------------------------------------------------------------------------
# Stage 3: format the markdown comment and upsert it on the pull request.
# ---------------------------------------------------------------------------

write_commit_details() {
    local git_repo="$1" old_sha="$2" new_sha="$3"
    local compare_file="$OUTPUT_DIR/compare.json"

    # Same retry policy as the Go changelog tooling: three attempts with
    # 1s/2s backoff, to survive transient rate limits on the compare API.
    local ok=false attempt
    for attempt in 1 2 3; do
        if gh api "repos/$git_repo/compare/$old_sha...$new_sha" > "$compare_file" 2>/dev/null; then
            ok=true
            break
        fi
        if (( attempt < 3 )); then
            sleep "$((1 << (attempt - 1)))"
        fi
    done
    if [[ "$ok" != true ]]; then
        printf '_Commit details unavailable._\n'
        return 0
    fi

    local ahead_by
    ahead_by=$(jq -r '.ahead_by // 0' "$compare_file")

    # First line of each commit message paired with its SHA, filtered to
    # conventional feat/fix subjects (same rule as the operator-changelog
    # comment). Fields are separated by the ASCII unit separator so that
    # empty values survive the read (a tab would collapse them).
    local commits
    commits=$(jq -r '
        [.commits[]
            | select(.commit.message | split("\n")[0] | test("^(feat|fix)(\\([^)]+\\))?!?: "))
            | [(.commit.message | split("\n")[0]), .sha]
            | join("\u001f")][]' "$compare_file" || true)

    if [[ -n "$commits" ]]; then
        local base_url="https://github.com/$git_repo"
        while IFS=$'\x1f' read -r subject sha; do
            # One bullet per commit with a short-SHA link to the commit:
            # - <commit message> ([<short-sha>](<link to commit>))
            printf -- '- %s ([%s](%s/commit/%s))\n' \
                "$subject" "${sha:0:12}" "$base_url" "$sha"
        done <<< "$commits"
        if (( ahead_by >= COMMIT_MAX_FROM_COMPARE )); then
            printf '\n_Showing the first %d commits only; results may be incomplete._\n' \
                "$COMMIT_MAX_FROM_COMPARE"
        fi
    elif (( ahead_by >= COMMIT_MAX_FROM_COMPARE )); then
        printf '_No notable commits (feat/fix) in the first %d commits; results may be incomplete._\n' \
            "$COMMIT_MAX_FROM_COMPARE"
    else
        printf '_No notable commits (feat/fix)._\n'
    fi
}

write_repo_section() {
    local git_repo="$1" image="$2" old_sha="$3" new_sha="$4"

    printf '\n'
    if ! sha_ok "$old_sha" || ! sha_ok "$new_sha"; then
        printf '**%s** (%s) _revision info unavailable_\n' "$git_repo" "$image"
        return 0
    fi

    local base_url="https://github.com/$git_repo"
    if [[ "$old_sha" == "$new_sha" ]]; then
        # shellcheck disable=SC2016  # backticks are literal markdown code spans
        printf '**%s** (%s) [`%s`](%s/commit/%s) (unchanged)\n' \
            "$git_repo" "$image" "${old_sha:0:12}" "$base_url" "$old_sha"
        return 0
    fi

    # shellcheck disable=SC2016  # backticks are literal markdown code spans
    printf '**%s** (%s) [`%s`](%s/commit/%s) → [`%s`](%s/commit/%s) ([compare](%s/compare/%s...%s))\n' \
        "$git_repo" "$image" \
        "${old_sha:0:12}" "$base_url" "$old_sha" \
        "${new_sha:0:12}" "$base_url" "$new_sha" \
        "$base_url" "$old_sha" "$new_sha"

    write_commit_details "$git_repo" "$old_sha" "$new_sha"

    # Warnings produced by osp_index_info (for example a new revision that
    # predates the old one) are rendered per component.
    while IFS= read -r warning; do
        if [[ -n "$warning" ]]; then
            printf -- '- _Warning: %s_\n' "$warning"
        fi
    done < <(jq -r --arg repo "$git_repo" '.changes[$repo].warning // [] | .[]' "$CHANGELOG_JSON")
}

{
    printf '%s\n\n' "$MARKER"
    printf '### Pipelines Index Changelog\n\n'

    if [[ -n "$CHANGELOG_JSON" ]]; then
        # shellcheck disable=SC2016  # backticks are literal markdown code spans
        printf 'Index image `%s` → `%s`\n\n' \
            "$(short_ref "$old_image")" "$(short_ref "$new_image")"
        # shellcheck disable=SC2016  # backticks are literal markdown code spans
        printf 'Subscription channel `%s` (bundle prefix `%s`)\n\n' "$channel" "$bundle_prefix"
        printf '#### Component changes\n\n'

        if ! change_count=$(jq -r '.changes | length' "$CHANGELOG_JSON" 2>/dev/null); then
            die "could not parse osp_index_info output in $CHANGELOG_JSON"
        fi

        # Split the delta by COMPONENT_FILTER: listed components get a
        # per-component section below; everything else is only named in a
        # single "not shown" note. Reasons repos can appear between two
        # index images include new/retired operands.
        skipped_repos=""
        listed_changes=0
        while read -r changed_repo; do
            [[ -n "$changed_repo" ]] || continue
            if listed_component "$changed_repo"; then
                listed_changes=$((listed_changes + 1))
            else
                skipped_repos+="${skipped_repos:+, }$changed_repo"
            fi
        done < <(jq -r '.changes | keys[]' "$CHANGELOG_JSON")

        if [[ "$change_count" -eq 0 ]]; then
            printf '_No upstream component changes detected between the two index images._\n'
        else
            if (( listed_changes == 0 )); then
                printf '_None of the tracked components (%s) changed between the two index images._\n' \
                    "${COMPONENT_FILTER// /, }"
            fi
            # Fields are separated by the ASCII unit separator so that empty
            # values survive the read (a tab would collapse them).
            while IFS=$'\x1f' read -r git_repo image old_sha new_sha; do
                listed_component "$git_repo" || continue
                write_repo_section "$git_repo" "$image" "$old_sha" "$new_sha"
            done < <(jq -r '
                .changes | to_entries | sort_by(.key)[] |
                [.key, (.value.image // ""),
                 (.value.old_sha // ""), (.value.new_sha // "")] |
                join("\u001f")' "$CHANGELOG_JSON")
            if [[ -n "$skipped_repos" ]]; then
                printf '\n_Not shown (outside the tracked component list): %s._\n' "$skipped_repos"
            fi
        fi
    else
        printf 'The catalog index image is unchanged; this pull request changes image overrides in the Subscription:\n\n'
        # Backticks are stripped so PR-controlled content cannot break out
        # of the fenced blocks.
        printf 'Before:\n\n```yaml\n'
        if [[ -n "$old_overrides" ]]; then
            printf '%s\n' "$old_overrides" | tr -d '`'
        else
            printf '(none)\n'
        fi
        # shellcheck disable=SC2016  # backticks are literal markdown fences
        printf '```\n\nAfter:\n\n```yaml\n'
        if [[ -n "$new_overrides" ]]; then
            printf '%s\n' "$new_overrides" | tr -d '`'
        else
            printf '(none)\n'
        fi
        printf '```\n'
    fi

    printf '\n<sub>Generated by the pipeline-service-changelog workflow; data from [osp_index_info](https://github.com/openshift-pipelines/tekshift-team-automation/tree/main/osp_index_info).</sub>\n'
} > "$COMMENT_FILE"

if [[ -n "${DRY_RUN:-}" ]]; then
    log "DRY_RUN set; printing the comment instead of posting it"
    cat "$COMMENT_FILE"
    exit 0
fi

: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must be set (owner/repo)}"
: "${PR_NUMBER:?PR_NUMBER must be set}"
export GH_TOKEN="${GH_TOKEN:-${GITHUB_TOKEN:-}}"
[[ -n "$GH_TOKEN" ]] || die "GH_TOKEN or GITHUB_TOKEN must be set"

# Upsert the comment: update the existing marker comment if there is one,
# so force-pushes and re-runs keep exactly one comment per pull request.
comment_id=$(gh api "repos/$GITHUB_REPOSITORY/issues/$PR_NUMBER/comments" --paginate \
    --jq ".[] | select(.body | contains(\"$MARKER\")) | .id" | head -n 1 || true)

if [[ -n "$comment_id" ]]; then
    log "updating changelog comment $comment_id on $GITHUB_REPOSITORY#$PR_NUMBER"
    gh api --method PATCH "repos/$GITHUB_REPOSITORY/issues/comments/$comment_id" \
        -f body=@"$COMMENT_FILE"
else
    log "creating changelog comment on $GITHUB_REPOSITORY#$PR_NUMBER"
    gh pr comment "$PR_NUMBER" --repo "$GITHUB_REPOSITORY" --body-file "$COMMENT_FILE"
fi

log "done; comment and raw JSON kept in $OUTPUT_DIR"
