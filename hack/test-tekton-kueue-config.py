#!/usr/bin/env python3
"""
Tekton-Kueue Configuration Test

A comprehensive test suite that validates the CEL expressions in the tekton-kueue configuration by:

1. **Reading configuration dynamically** from specified config files
2. **Getting the image** from specified kustomization files
3. **Running mutations** using the actual tekton-kueue container via podman
4. **Validating results** against expected annotations, labels, and priority classes

Usage:
    # Check if all prerequisites are met
    python hack/test-tekton-kueue-config.py --check-setup

    # Run all tests
    python hack/test-tekton-kueue-config.py

    # Run tests with verbose output
    python hack/test-tekton-kueue-config.py --verbose

Test Scenarios:
    Each test can now specify its own config file and kustomization file,
    allowing testing of multiple configurations and images.

Prerequisites:
    - Python 3 with PyYAML
    - Podman (for running the tekton-kueue container)
    - Access to the tekton-kueue images specified in the kustomizations

CI/CD Integration:
    The test runs automatically on pull requests via the GitHub action
    `.github/workflows/test-tekton-kueue-config.yaml` when:
    - Changes are made to `components/kueue/**`
    - The test script itself is modified
    - The workflow file is modified

    The test will **FAIL** (not skip) if any prerequisites are missing, ensuring
    issues are caught early in CI/CD pipelines.
"""

import subprocess
import tempfile
import os
import yaml
import unittest
from pathlib import Path
from typing import Dict, Any, TypedDict, NotRequired
from dataclasses import dataclass
import sys
from copy import deepcopy


@dataclass
class TestConfig:
    config_file: Path
    kustomization_file: Path
    image: str


class ConfigCombination(TypedDict):
    name: str
    config_file: str
    kustomization_file: str


class TestCombination(TypedDict):
    pipelinerun_key: str
    config_key: str
    expected: ExpectedResults | None


class PipelineRunMetadata(TypedDict, total=False):
    name: str
    namespace: str
    labels: Dict[str, str]
    annotations: Dict[str, str]


class PipelineRunDefinition(TypedDict):
    apiVersion: str
    kind: str
    metadata: PipelineRunMetadata
    spec: Dict[str, Any]  # More flexible since PipelineRun specs can vary


class ExpectedResults(TypedDict):
    annotations: Dict[str, str]
    labels: Dict[str, str]
    managed_by: NotRequired[str | None]


class PipelineRunTestData(TypedDict):
    pipelinerun: PipelineRunDefinition
    expected: ExpectedResults


def get_tekton_kueue_image(kustomization_file: Path) -> str:
    """Read the tekton-kueue image from the given kustomization file."""
    try:
        with open(kustomization_file, 'r') as f:
            kustomization = yaml.safe_load(f)

        # Look for the tekton-kueue image in the images section
        images = kustomization.get('images', [])
        for image in images:
            if image.get('name') in ('konflux-ci/tekton-kueue', 'ghcr.io/tektoncd/tekton-kueue'):
                new_name = image.get('newName', '')
                new_tag = image.get('newTag', '')
                if new_name and new_tag:
                    return f"{new_name}:{new_tag}"

        raise ValueError("tekton-kueue image not found in kustomization")

    except Exception as e:
        raise RuntimeError(f"Failed to read tekton-kueue image from {kustomization_file}: {e}")

def resolve_path(path_str: str, repo_root: Path) -> Path:
    """Resolve a path string to an absolute Path, handling both relative and absolute paths."""
    if Path(path_str).is_absolute():
        return Path(path_str)
    return repo_root / path_str


def validate_config_combination(config_key: str, repo_root: Path) -> TestConfig:
    """Validate and resolve config and kustomization files for a config combination."""
    config_data = CONFIG_COMBINATIONS[config_key]

    config_file = resolve_path(config_data["config_file"], repo_root)
    kustomization_file = resolve_path(config_data["kustomization_file"], repo_root)

    # Validate files exist
    if not config_file.exists():
        raise FileNotFoundError(f"Config file not found for config '{config_key}': {config_file}")

    if not kustomization_file.exists():
        raise FileNotFoundError(f"Kustomization file not found for config '{config_key}': {kustomization_file}")

    # Get image from kustomization
    image = get_tekton_kueue_image(kustomization_file)

    return TestConfig(
        config_file=config_file,
        kustomization_file=kustomization_file,
        image=image
    )


def check_prerequisites(should_print: bool = True) -> Dict[str, TestConfig]:
    """Check that all prerequisites are available and pre-process config combinations."""
    messages = ["Checking prerequisites..."]
    repo_root = Path(__file__).parent.parent

    # Check podman availability
    try:
        result = subprocess.run(["podman", "--version"], capture_output=True, check=True, text=True)
        podman_version = result.stdout.strip()
        messages.append(f"✓ Podman available: {podman_version}")
    except (subprocess.CalledProcessError, FileNotFoundError):
        raise RuntimeError("Podman not available")

    # Pre-process all unique config combinations
    processed_configs: Dict[str, TestConfig] = {}

    for _, test_combination in TEST_COMBINATIONS.items():
        config_key = test_combination["config_key"]

        # Only process each config combination once
        if config_key not in processed_configs:
            try:
                config = validate_config_combination(config_key, repo_root)
                processed_configs[config_key] = config
                messages.append(f"✓ Config '{config_key}': {config.config_file}, image={config.image}")
            except Exception as e:
                raise RuntimeError(f"Config '{config_key}' validation failed: {e}")

    if should_print:
        for message in messages:
            print(message)

    return processed_configs


_PAC_EVENT = "pipelinesascode.tekton.dev/event-type"
_PAC_TEST_EVENT = "pac.test.appstudio.openshift.io/event-type"
_SHA_TITLE = "pipelinesascode.tekton.dev/sha-title"
_GIT_TITLE = "kueue.konflux-ci.dev/git-title"
_SOURCE_BRANCH = "pipelinesascode.tekton.dev/source-branch"
_TARGET_BRANCH = "pipelinesascode.tekton.dev/branch"
_SOURCE_REPO_URL = "pipelinesascode.tekton.dev/source-repo-url"
_REPO_URL = "pipelinesascode.tekton.dev/repo-url"
_UPSTREAM_REPO = "https://github.com/owner/repo"
_FORK_REPO = "https://github.com/fork-owner/repo"


def _cve_pipelinerun(description, priority, event_label, annotations=None, extra_labels=None):
    """Build a PipelineRun whose only scheduling signal is the CVE priority branch."""
    labels = {event_label[0]: event_label[1]}
    if extra_labels:
        labels.update(extra_labels)
    metadata = {
        "name": "cve-priority",
        "namespace": "default",
        "labels": labels,
    }
    if annotations:
        metadata["annotations"] = annotations
    return {
        "name": description,
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": metadata,
            "spec": {
                "pipelineRef": {"name": "build-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}],
            },
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": priority,
            },
        },
    }


# Test PipelineRun definitions (reusable across different configs)
PIPELINERUN_DEFINITIONS: Dict[str, PipelineRunTestData] = {
    "multiplatform_new": {
        "name": "Multi-platform pipeline (new style with build-platforms parameter)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-multiplatform-new",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "build-pipeline"},
                "params": [
                    {
                        "name": "build-platforms",
                        "value": ["linux/amd64", "linux/arm64", "linux/s390x"]
                    },
                    {"name": "other-param", "value": "test"}
                ],
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "2"
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },

    "multiplatform_old": {
        "name": "Multi-platform pipeline (old style with PLATFORM parameters)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-multiplatform-old",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "pull_request"
                }
            },
            "spec": {
                "pipelineSpec": {
                    "tasks": [
                        {
                            "name": "build-task-amd64",
                            "params": [{"name": "PLATFORM", "value": "linux/amd64"}],
                            "taskRef": {"name": "build-task"}
                        },
                        {
                            "name": "build-task-arm64",
                            "params": [{"name": "PLATFORM", "value": "linux/arm64"}],
                            "taskRef": {"name": "build-task"}
                        },
                        {
                            "name": "other-task",
                            "taskRef": {"name": "other-task"}
                        }
                    ]
                },
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "2"
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build"
            }
        }
    },
    "multiplatform_old_no_pipelineSpecTasks": {
        "name": "Multi-platform pipeline (old style with PLATFORM parameters): no tasks in pipelineSpec",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-multiplatform-old",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "pull_request"
                }
            },
            "spec": {
                "pipelineSpec": {
                    "description": "foo", # a completely empty pipelineSpec is not allowed
                    "tasks": None,
                },
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
                "pipelinesascode.tekton.dev/event-type": "pull_request"
            }
        }
    },
    "multiplatform_old_empty_pipelineSpecTasks": {
        "name": "Multi-platform pipeline (old style with PLATFORM parameters): empty tasks in pipelineSpec",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-multiplatform-old",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "pull_request"
                }
            },
            "spec": {
                "pipelineSpec": {
                    "description": "foo", # a completely empty pipelineSpec is not allowed
                    "tasks": [],
                },
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
                "pipelinesascode.tekton.dev/event-type": "pull_request"
            }
        }
    },

    "gitlab_merge_request_build": {
        "name": "Build pipeline triggered by gitlab merge request",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "gitlab_merge_request_build",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "Merge_Request"
                }
            },
            "spec": {
                "pipelineRef": {"name": "merge-request-build-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
                "pipelinesascode.tekton.dev/event-type": "Merge_Request"
            }
        }
    },
    "gitlab_merge_request_test": {
        "name": "Testing pipeline triggered by gitlab merge request",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "gitlab_merge_request_test",
                "namespace": "default",
                "labels": {
                    "pac.test.appstudio.openshift.io/event-type": "Merge_Request"
                }
            },
            "spec": {
                "pipelineRef": {"name": "merge-request-test-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-test",
                "pac.test.appstudio.openshift.io/event-type": "Merge_Request"
            }
        }
    },

    "release_managed": {
        "name": "Release managed pipeline",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-release-managed",
                "namespace": "default",
                "labels": {
                    "appstudio.openshift.io/service": "release",
                    "pipelines.appstudio.openshift.io/type": "managed"
                }
            },
            "spec": {
                "pipelineRef": {"name": "release-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-konflux-release": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }
    },

    "release_tenant": {
        "name": "Release tenant pipeline",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-release-tenant",
                "namespace": "default-tenant",
                "labels": {
                    "appstudio.openshift.io/service": "release",
                    "release.appstudio.openshift.io/namespace": "default-tenant"
                }
            },
            "spec": {
                "pipelineRef": {"name": "release-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-konflux-release": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-tenant-release"
            }
        }
    },

    "mintmaker": {
        "name": "Mintmaker dependency update",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-mintmaker",
                "namespace": "mintmaker"
            },
            "spec": {
                "pipelineRef": {"name": "dependency-update-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-mintmaker": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-dependency-update"
            }
        }
    },

    "nudge_pipelinerun": {
        "name": "Multi-platform pipeline with user-specific priority (new style)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "nudging-pipelinerun",
                "namespace": "default",
                "labels": {
                    "build.appstudio.redhat.com/type": "nudge",
                    # make sure the nudge type overrides this
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "renovate"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "build.appstudio.redhat.com/type": "nudge",
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-nudge"
            }
        }
    },

    "nudge_pipelinerun_prod": {
        "name": "Multi-platform pipeline with user-specific priority (new style)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "nudging-pipelinerun",
                "namespace": "default",
                "labels": {
                    "build.appstudio.redhat.com/type": "nudge",
                    # make sure the nudge type overrides this
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "renovate"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "build.appstudio.redhat.com/type": "nudge",
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-nudge"
            }
        }
    },

    "build-test-comment": {
        "name": "build pipeline triggered via /test comment",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "build-test-comment",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "test-comment"
                }
            },
            "spec": {
                "pipelineRef": {"name": "build-test-comment-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
                "pipelinesascode.tekton.dev/event-type": "test-comment"
            }
        }
    },

    "build-retest-comment": {
        "name": "build pipeline triggered via /retest check comment",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "build-retest-comment",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "retest-comment"
                }
            },
            "spec": {
                "pipelineRef": {"name": "build-retest-comment-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
                "pipelinesascode.tekton.dev/event-type": "retest-comment"
            }
        }
    },

    "build-retest-all-comment": {
        "name": "build pipeline triggered via /retest comment",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "build-retest-all-comment",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "retest-all-comment"
                }
            },
            "spec": {
                "pipelineRef": {"name": "build-retest-all-comment-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
                "pipelinesascode.tekton.dev/event-type": "retest-all-comment"
            }
        }
    },

    "build-ok-to-test-comment": {
        "name": "build pipeline triggered via /ok-to-test comment",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "build-ok-to-test-comment",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "ok-to-test-comment"
                }
            },
            "spec": {
                "pipelineRef": {"name": "build-ok-to-test-comment-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
                "pipelinesascode.tekton.dev/event-type": "ok-to-test-comment"
            }
        }
    },

    "test-test-comment": {
        "name": "pipeline triggered via /test comment",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-comment",
                "namespace": "default",
                "labels": {
                    "pac.test.appstudio.openshift.io/event-type": "test-comment"
                }
            },
            "spec": {
                "pipelineSpec": {
                    "description": "foo", # a completely empty pipelineSpec is not allowed
                    "tasks": [],
                },
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-test",
                "pac.test.appstudio.openshift.io/event-type": "test-comment"
            }
        }
    },

    "test-retest-comment": {
        "name": "pipeline triggered via /retest check comment",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "retest-comment",
                "namespace": "default",
                "labels": {
                    "pac.test.appstudio.openshift.io/event-type": "retest-comment"
                }
            },
            "spec": {
                "pipelineSpec": {
                    "description": "foo", # a completely empty pipelineSpec is not allowed
                    "tasks": [],
                },
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-test",
                "pac.test.appstudio.openshift.io/event-type": "retest-comment"
            }
        }
    },

    "test-retest-all-comment": {
        "name": "pipeline triggered via /retest comment",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "retest-all-comment",
                "namespace": "default",
                "labels": {
                    "pac.test.appstudio.openshift.io/event-type": "retest-all-comment"
                }
            },
            "spec": {
                "pipelineSpec": {
                    "description": "foo", # a completely empty pipelineSpec is not allowed
                    "tasks": [],
                },
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-test",
                "pac.test.appstudio.openshift.io/event-type": "retest-all-comment"
            }
        }
    },

    "test-ok-to-test-comment": {
        "name": "pipeline triggered via /ok-to-test comment",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "ok-to-test-comment",
                "namespace": "default",
                "labels": {
                    "pac.test.appstudio.openshift.io/event-type": "ok-to-test-comment"
                }
            },
            "spec": {
                "pipelineSpec": {
                    "description": "foo", # a completely empty pipelineSpec is not allowed
                    "tasks": [],
                },
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-test",
                "pac.test.appstudio.openshift.io/event-type": "ok-to-test-comment"
            }
        }
    },

    "integration_test_push": {
        "name": "Integration test pipeline (push event)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-integration-test-push",
                "namespace": "default",
                "labels": {
                    "pac.test.appstudio.openshift.io/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "integration-test-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-test"
            }
        }
    },

    "integration_test_pr": {
        "name": "Integration test pipeline (pull request event)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-integration-test-pr",
                "namespace": "default",
                "labels": {
                    "pac.test.appstudio.openshift.io/event-type": "pull_request"
                }
            },
            "spec": {
                "pipelineRef": {"name": "integration-test-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-test"
            }
        }
    },

    "default_priority": {
        "name": "Default pipeline (no special labels)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-default",
                "namespace": "default"
            },
            "spec": {
                "pipelineRef": {"name": "default-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-default"
            }
        }
    },

    "internal_pipelinerun_child": {
        "name": "Internal-pipelinerun child pipeline (e.g., signing pipeline)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-internal-pipelinerun-child",
                "namespace": "default",
                "labels": {
                    "internal-services.appstudio.openshift.io/pipelinerun-uid": "12345678-1234-1234-1234-123456789012"
                }
            },
            "spec": {
                "pipelineRef": {"name": "signing-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {},
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }
    },

    "multiplatform_new_string_param": {
        "name": "Multi-platform pipeline with build-platforms as string (invalid type)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-multiplatform-string-param",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "build-pipeline"},
                "params": [
                    {
                        "name": "build-platforms",
                        "value": "linux/amd64"
                    },
                    {"name": "other-param", "value": "test"}
                ],
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/validation-error": "build-platforms parameter must be an array of platform strings, got a non-array value",
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },

    "aws_platforms_only": {
        "name": "Multi-platform pipeline with AWS platforms only (new style)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-aws-platforms-only",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "build-pipeline"},
                "params": [
                    {
                        "name": "build-platforms",
                        "value": ["linux/arm64", "darwin/amd64", "windows/amd64"]
                    },
                    {"name": "other-param", "value": "test"}
                ],
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-darwin-amd64": "1",
                "kueue.konflux-ci.dev/requests-windows-amd64": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "3"  # All 3 platforms request aws-ip (none in excluded list)
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },

    "mixed_platforms_excluded_included": {
        "name": "Multi-platform pipeline with mix of excluded and AWS platforms (new style)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-mixed-platforms",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "build-pipeline"},
                "params": [
                    {
                        "name": "build-platforms",
                        "value": ["linux/amd64", "linux/s390x", "linux/ppc64le", "linux/arm64", "darwin/amd64"]
                    }
                ],
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-linux-ppc64le": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-darwin-amd64": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "3"
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },

    "user-specific-priority": {
        "name": "Multi-platform pipeline with user-specific priority (new style)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-user-specific-priority",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "push",
                    "kueue.x-k8s.io/priority-class": "konflux-user-specific"
                }
            },
            "spec": {
                "pipelineRef": {"name": "build-pipeline"},
                "params": [
                    {
                        "name": "build-platforms",
                        "value": ["linux/amd64", "linux/s390x", "linux/ppc64le", "linux/arm64", "darwin/amd64"]
                    }
                ],
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-linux-ppc64le": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-darwin-amd64": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "3"
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-user-specific"
            }
        }
    },

    "prefer-new-parameters": {
        "name": "Only use new platform parameters when both old and new parameters exist",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "prefer-new-platform-parameters",
                "namespace": "default",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "push",
                }
            },
            "spec": {
                "params": [
                    {
                        "name": "build-platforms",
                        "value": ["linux/amd64", "linux/arm64", "linux/s390x"]
                    },
                    {
                        "name": "other-param",
                        "value": "test"
                    }
                ],
                "pipelineSpec": {
                    "tasks": [
                        {
                            "name": "build-task-amd64",
                            "params": [{"name": "PLATFORM", "value": "linux/amd64"}],
                            "taskRef": {"name": "build-task"}
                        },
                        {
                            "name": "build-task-arm64",
                            "params": [{"name": "PLATFORM", "value": "linux/arm64"}],
                            "taskRef": {"name": "build-task"}
                        },
                        {
                            "name": "other-task",
                            "taskRef": {"name": "other-task"}
                        }
                    ]
                },
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "2",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build",
            }
        }
    },

    "ocp_prod_release": {
        "name": "OCP production release pipeline",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-ocp-prod-release",
                "namespace": "default",
                "labels": {
                    "release.appstudio.openshift.io/name": "ocp-prod-4-13-63-extras-20260122082117"
                }
            },
            "spec": {
                "pipelineRef": {"name": "ocp-release-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-prod-release"
            }
        }
    },

    "ocp_stage_release": {
        "name": "OCP staging release pipeline",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "test-ocp-stage-release",
                "namespace": "default",
                "labels": {
                    "release.appstudio.openshift.io/name": "ocp-stage-4-20-14-fbc-20260206215351"
                }
            },
            "spec": {
                "pipelineRef": {"name": "ocp-release-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-stage-release"
            }
        }
    },

    "mintmaker_triggered_tenant_pipelinerun": {
        "name": "Mintmaker-triggered pipeline in tenant namespace",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "mintmaker-component-update",
                "namespace": "tenant-workspace-123",
                "annotations": {
                    "pipelinesascode.tekton.dev/source-branch": "konflux/mintmaker/ansible-automation-platform-devel/lock-file-maintenance",
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "component-build"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-mintmaker-triggered"
            }
        }
    },

    "mintmaker_triggered_in_mintmaker_namespace": {
        "name": "Mintmaker-triggered pipeline in mintmaker namespace (excluded)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "mintmaker-internal-pipeline",
                "namespace": "mintmaker",
                "annotations": {
                    "pipelinesascode.tekton.dev/source-branch": "konflux/mintmaker/component-abc-update-v1.2.3",
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "internal-pipeline"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-mintmaker": "1"
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-dependency-update"
            }
        }
    },

    "tenant_pipelinerun_without_mintmaker_label": {
        "name": "Tenant pipeline without mintmaker label (standard priority)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "regular-build",
                "namespace": "tenant-workspace-456",
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "component-build"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },

    "hummingbird_chore_branch_pr": {
        "name": "Hummingbird chore branch (pull_request in hummingbird-tenant)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "lockfile-update-build",
                "namespace": "hummingbird-tenant",
                "annotations": {
                    "pipelinesascode.tekton.dev/source-branch": "chore/lockfile-update/caddy/rawhide",
                    "pipelinesascode.tekton.dev/event-type": "pull_request"
                },
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "pull_request"
                }
            },
            "spec": {
                "pipelineRef": {"name": "component-build"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build"
            }
        }
    },

    "hummingbird_chore_branch_push": {
        "name": "Hummingbird chore branch (push in hummingbird-tenant)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "lockfile-update-post-merge",
                "namespace": "hummingbird-tenant",
                "annotations": {
                    "pipelinesascode.tekton.dev/source-branch": "chore/lockfile-update/nginx/hummingbird",
                    "pipelinesascode.tekton.dev/event-type": "push"
                },
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "push"
                }
            },
            "spec": {
                "pipelineRef": {"name": "component-build"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },

    "other_tenant_chore_branch": {
        "name": "Chore branch in non-hummingbird namespace (should not get hummingbird priority)",
        "pipelinerun": {
            "apiVersion": "tekton.dev/v1",
            "kind": "PipelineRun",
            "metadata": {
                "name": "other-tenant-chore-build",
                "namespace": "other-tenant",
                "annotations": {
                    "pipelinesascode.tekton.dev/source-branch": "chore/lockfile-update/something",
                    "pipelinesascode.tekton.dev/event-type": "pull_request"
                },
                "labels": {
                    "pipelinesascode.tekton.dev/event-type": "pull_request"
                }
            },
            "spec": {
                "pipelineRef": {"name": "component-build"},
                "workspaces": [{"name": "shared-workspace", "emptyDir": {}}]
            }
        },
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build"
            }
        }
    },

    "cve_push_sha_title": _cve_pipelinerun(
        "push sha-title contains a CVE id, including a trailing newline",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "push"),
        {_SHA_TITLE: "fix CVE-2024-12345\n"},
    ),
    "cve_push_security_fix": _cve_pipelinerun(
        "push subject says security fix and has no CVE id",
        "konflux-post-merge-build",
        (_PAC_EVENT, "push"),
        {_SHA_TITLE: "security fix"},
    ),
    "cve_pr_git_title": _cve_pipelinerun(
        "pull request git-title contains a CVE id and sha-title does not",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "pull_request"),
        {
            _SHA_TITLE: "fix openssl build",
            _GIT_TITLE: "fix: CVE-2024-12345 openssl",
        },
    ),
    "cve_test_push_sha_title": _cve_pipelinerun(
        "integration test push whose sha-title contains a CVE id stays a test",
        "konflux-post-merge-test",
        (_PAC_TEST_EVENT, "push"),
        {_SHA_TITLE: "fix CVE-2024-12345\n"},
    ),
    "cve_push_github_merge_body": _cve_pipelinerun(
        "GitHub merge commit carries the CVE id in the message body",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "push"),
        {_SHA_TITLE: "Merge pull request #4821 from org/branch\n\nCVE-2024-12345\n"},
        {"pipelinesascode.tekton.dev/pull-request": "4821"},
    ),
    "cve_push_gitlab_git_title": _cve_pipelinerun(
        "GitLab merge sha-title has no CVE id; git-title body does",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "push"),
        {
            _SHA_TITLE: "Merge branch 'cve-fix' into 'main'",
            _GIT_TITLE: "Merge branch 'cve-fix' into 'main'\n\nCVE-2024-12345 openssl",
        },
    ),
    "cve_push_gitlab_sha_only": _cve_pipelinerun(
        "GitLab merge sha-title without git-title stays a normal post-merge build",
        "konflux-post-merge-build",
        (_PAC_EVENT, "push"),
        {_SHA_TITLE: "Merge branch 'cve-fix' into 'main'"},
    ),
    "cve_push_gitlab_git_title_true": _cve_pipelinerun(
        "git-title set to true without a CVE id stays a normal post-merge build",
        "konflux-post-merge-build",
        (_PAC_EVENT, "push"),
        {
            _SHA_TITLE: "Merge branch 'cve-fix' into 'main'",
            _GIT_TITLE: "true",
        },
    ),
    "cve_pr_sha_title": _cve_pipelinerun(
        "pull request sha-title contains a CVE id",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "pull_request"),
        {_SHA_TITLE: "fix CVE-2024-12345\n"},
    ),
    "cve_push_bump_openssl": _cve_pipelinerun(
        "dependency bump git-title without a CVE id stays a normal post-merge build",
        "konflux-post-merge-build",
        (_PAC_EVENT, "push"),
        {_GIT_TITLE: "bump openssl to 3.2.1"},
    ),
    "cve_push_no_title": _cve_pipelinerun(
        "push with neither title annotation stays a normal post-merge build",
        "konflux-post-merge-build",
        (_PAC_EVENT, "push"),
    ),
    "cve_push_lowercase": _cve_pipelinerun(
        "lowercase cve id in sha-title still matches",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "push"),
        {_SHA_TITLE: "fix cve-2024-12345\n"},
    ),
    "cve_push_four_digit": _cve_pipelinerun(
        "push sha-title with a four-digit CVE sequence matches",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "push"),
        {_SHA_TITLE: "fix CVE-2024-1234\n"},
    ),
    "cve_push_short_sequence": _cve_pipelinerun(
        "push sha-title with a three-digit sequence stays a normal post-merge build",
        "konflux-post-merge-build",
        (_PAC_EVENT, "push"),
        {_SHA_TITLE: "fix CVE-2024-123\n"},
    ),
    "cve_gitlab_push_sha_title": _cve_pipelinerun(
        "GitLab Push event whose sha-title contains a CVE id",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "Push"),
        {_SHA_TITLE: "fix CVE-2024-12345\n"},
    ),
    "cve_gitlab_push_no_match": _cve_pipelinerun(
        "GitLab Push event without a CVE id stays a normal post-merge build",
        "konflux-post-merge-build",
        (_PAC_EVENT, "Push"),
        {_SHA_TITLE: "Merge branch 'feature' into 'main'"},
    ),
    "cve_gitlab_push_queue_prefix": _cve_pipelinerun(
        "GitLab Push whose branch starts with the GitHub queue prefix stays post-merge",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "Push"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "gh-readonly-queue/main/pr-2987-bda9b312bf224a6b5fb1e7ed6ae76dd9e6b1b75b",
        },
    ),
    "gitlab_push_queue_prefix_plain": _cve_pipelinerun(
        "GitLab Push whose branch starts with the GitHub queue prefix and has no CVE id stays post-merge",
        "konflux-post-merge-build",
        (_PAC_EVENT, "Push"),
        {
            _SHA_TITLE: "Merge branch 'feature' into 'main'",
            _SOURCE_BRANCH: "gh-readonly-queue/main/pr-2987-bda9b312bf224a6b5fb1e7ed6ae76dd9e6b1b75b",
        },
    ),
    "cve_gitlab_push_queue_refs_heads": _cve_pipelinerun(
        "GitLab Push whose refs/heads branch starts with the GitHub queue prefix stays post-merge",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "Push"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "refs/heads/gh-readonly-queue/main/pr-7-54e7d2bfec0e0570915f5770c890407c714e6139",
        },
    ),
    "gitlab_push_queue_refs_heads_plain": _cve_pipelinerun(
        "GitLab Push whose refs/heads branch starts with the GitHub queue prefix and has no CVE id stays post-merge",
        "konflux-post-merge-build",
        (_PAC_EVENT, "Push"),
        {
            _SHA_TITLE: "Merge branch 'feature' into 'main'",
            _SOURCE_BRANCH: "refs/heads/gh-readonly-queue/main/pr-7-54e7d2bfec0e0570915f5770c890407c714e6139",
        },
    ),
    "cve_merge_queue_push": _cve_pipelinerun(
        "merge-queue push whose sha-title contains a CVE id stays pre-merge",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "push"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "gh-readonly-queue/main/pr-2987-bda9b312bf224a6b5fb1e7ed6ae76dd9e6b1b75b",
        },
    ),
    "merge_queue_push_plain": _cve_pipelinerun(
        "merge-queue push without a CVE id stays an ordinary pre-merge build",
        "konflux-pre-merge-build",
        (_PAC_EVENT, "push"),
        {
            _SHA_TITLE: "merge queue",
            _SOURCE_BRANCH: "gh-readonly-queue/main/pr-2987-bda9b312bf224a6b5fb1e7ed6ae76dd9e6b1b75b",
        },
    ),
    "cve_merge_queue_push_refs_heads": _cve_pipelinerun(
        "refs/heads merge-queue push whose sha-title contains a CVE id stays pre-merge",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "push"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "refs/heads/gh-readonly-queue/main/pr-7-54e7d2bfec0e0570915f5770c890407c714e6139",
        },
    ),
    "merge_queue_push_refs_heads_plain": _cve_pipelinerun(
        "refs/heads merge-queue push without a CVE id stays an ordinary pre-merge build",
        "konflux-pre-merge-build",
        (_PAC_EVENT, "push"),
        {
            _SHA_TITLE: "merge queue",
            _SOURCE_BRANCH: "refs/heads/gh-readonly-queue/main/pr-7-54e7d2bfec0e0570915f5770c890407c714e6139",
        },
    ),
    "cve_merge_queue_retest": _cve_pipelinerun(
        "retest of a merge-queue branch with a CVE id stays pre-merge",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "gh-readonly-queue/main/pr-2987-bda9b312bf224a6b5fb1e7ed6ae76dd9e6b1b75b",
            _TARGET_BRANCH: "gh-readonly-queue/main/pr-2987-bda9b312bf224a6b5fb1e7ed6ae76dd9e6b1b75b",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "merge_queue_retest_plain": _cve_pipelinerun(
        "retest of a merge-queue branch without a CVE id stays pre-merge",
        "konflux-pre-merge-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "rerun build",
            _SOURCE_BRANCH: "gh-readonly-queue/main/pr-2987-bda9b312bf224a6b5fb1e7ed6ae76dd9e6b1b75b",
            _TARGET_BRANCH: "gh-readonly-queue/main/pr-2987-bda9b312bf224a6b5fb1e7ed6ae76dd9e6b1b75b",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "cve_merge_queue_retest_refs_heads": _cve_pipelinerun(
        "retest of a refs/heads merge-queue branch with a CVE id stays pre-merge",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "refs/heads/gh-readonly-queue/main/pr-7-54e7d2bfec0e0570915f5770c890407c714e6139",
            _TARGET_BRANCH: "refs/heads/gh-readonly-queue/main/pr-7-54e7d2bfec0e0570915f5770c890407c714e6139",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "merge_queue_retest_refs_heads_plain": _cve_pipelinerun(
        "retest of a refs/heads merge-queue branch without a CVE id stays pre-merge",
        "konflux-pre-merge-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "rerun build",
            _SOURCE_BRANCH: "refs/heads/gh-readonly-queue/main/pr-7-54e7d2bfec0e0570915f5770c890407c714e6139",
            _TARGET_BRANCH: "refs/heads/gh-readonly-queue/main/pr-7-54e7d2bfec0e0570915f5770c890407c714e6139",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "cve_push_refs_heads_main": _cve_pipelinerun(
        "push of refs/heads/main whose sha-title contains a CVE id stays post-merge",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "push"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "refs/heads/main",
        },
    ),
    "push_main_plain": _cve_pipelinerun(
        "push of main without a CVE id stays a normal post-merge build",
        "konflux-post-merge-build",
        (_PAC_EVENT, "push"),
        {
            _SHA_TITLE: "update readme",
            _SOURCE_BRANCH: "main",
        },
    ),
    "cve_commit_retest_sha_title": _cve_pipelinerun(
        "retest on a pushed commit with a CVE id is a post-merge build",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "main",
            _TARGET_BRANCH: "refs/heads/main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
        {"pipelinesascode.tekton.dev/pull-request": "42"},
    ),
    "commit_retest_plain": _cve_pipelinerun(
        "retest on a pushed commit without a CVE id is a normal post-merge build",
        "konflux-post-merge-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "rerun build",
            _SOURCE_BRANCH: "main",
            _TARGET_BRANCH: "refs/heads/main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
        {"pipelinesascode.tekton.dev/pull-request": "42"},
    ),
    "cve_fork_retest_same_branch": _cve_pipelinerun(
        "fork pull request retest with the target branch name and a CVE id stays pre-merge",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "main",
            _TARGET_BRANCH: "main",
            _SOURCE_REPO_URL: _FORK_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
        {"pipelinesascode.tekton.dev/pull-request": "42"},
    ),
    "fork_retest_same_branch_plain": _cve_pipelinerun(
        "fork pull request retest with the target branch name and no CVE id stays pre-merge",
        "konflux-pre-merge-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "rerun build",
            _SOURCE_BRANCH: "main",
            _TARGET_BRANCH: "main",
            _SOURCE_REPO_URL: _FORK_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
        {"pipelinesascode.tekton.dev/pull-request": "42"},
    ),
    "cve_retest_same_branch_ambiguous": _cve_pipelinerun(
        "retest with equal branch names and no repository URLs stays pre-merge",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "main",
            _TARGET_BRANCH: "main",
        },
    ),
    "retest_same_branch_ambiguous_plain": _cve_pipelinerun(
        "retest with equal branch names, no repository URLs, and no CVE id stays pre-merge",
        "konflux-pre-merge-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "rerun build",
            _SOURCE_BRANCH: "main",
            _TARGET_BRANCH: "main",
        },
    ),
    "cve_retest_inner_refs_distinct": _cve_pipelinerun(
        "same-repo retest whose branches only match after removing every refs/heads/ stays pre-merge",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "refs/heads/topic/refs/heads/main",
            _TARGET_BRANCH: "topic/main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "retest_inner_refs_distinct_plain": _cve_pipelinerun(
        "same-repo retest whose branches only match after removing every refs/heads/ and has no CVE id stays pre-merge",
        "konflux-pre-merge-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "rerun build",
            _SOURCE_BRANCH: "refs/heads/topic/refs/heads/main",
            _TARGET_BRANCH: "topic/main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "cve_retest_inner_refs_match": _cve_pipelinerun(
        "same-repo retest matches after one leading refs/heads/ is removed and the rest is kept",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "refs/heads/topic/refs/heads/main",
            _TARGET_BRANCH: "topic/refs/heads/main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "retest_inner_refs_match_plain": _cve_pipelinerun(
        "same-repo retest without a CVE id matches after one leading refs/heads/ is removed",
        "konflux-post-merge-build",
        (_PAC_EVENT, "retest-comment"),
        {
            _SHA_TITLE: "rerun build",
            _SOURCE_BRANCH: "refs/heads/topic/refs/heads/main",
            _TARGET_BRANCH: "topic/refs/heads/main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "cve_commit_comment_sha_title": _cve_pipelinerun(
        "test comment on a pushed commit with a CVE id is a post-merge build",
        "konflux-post-merge-cve-build",
        (_PAC_EVENT, "test-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "main",
            _TARGET_BRANCH: "refs/heads/main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
        {"pipelinesascode.tekton.dev/pull-request": "42"},
    ),
    "cve_pr_comment_sha_title": _cve_pipelinerun(
        "pull request comment with a different source branch and a CVE id stays pre-merge",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "test-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "feature",
            _TARGET_BRANCH: "main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
        {"pipelinesascode.tekton.dev/pull-request": "42"},
    ),
    "commit_comment_plain": _cve_pipelinerun(
        "test comment on a pushed commit without a CVE id is a normal post-merge build",
        "konflux-post-merge-build",
        (_PAC_EVENT, "test-comment"),
        {
            _SHA_TITLE: "rerun build",
            _SOURCE_BRANCH: "main",
            _TARGET_BRANCH: "refs/heads/main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "pr_comment_plain": _cve_pipelinerun(
        "pull request comment with a different source branch and no CVE id stays pre-merge",
        "konflux-pre-merge-build",
        (_PAC_EVENT, "test-comment"),
        {
            _SHA_TITLE: "rerun build",
            _SOURCE_BRANCH: "feature",
            _TARGET_BRANCH: "main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "cve_ok_to_test_matching_branches": _cve_pipelinerun(
        "ok-to-test comment stays pre-merge when the branches and repository URLs match",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "ok-to-test-comment"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "main",
            _TARGET_BRANCH: "main",
            _SOURCE_REPO_URL: _UPSTREAM_REPO,
            _REPO_URL: _UPSTREAM_REPO,
        },
    ),
    "cve_merge_request_sha_title": _cve_pipelinerun(
        "GitLab merge request sha-title contains a CVE id",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "Merge_Request"),
        {_SHA_TITLE: "fix CVE-2024-12345\n"},
    ),
    "cve_retest_comment_sha_title": _cve_pipelinerun(
        "retest comment whose sha-title contains a CVE id stays in the pre-merge phase",
        "konflux-pre-merge-cve-build",
        (_PAC_EVENT, "retest-comment"),
        {_SHA_TITLE: "fix CVE-2024-12345\n"},
    ),
    "cve_nudge_sha_title": _cve_pipelinerun(
        "image nudge stays on the nudge class when sha-title contains a CVE id",
        "konflux-nudge",
        (_PAC_EVENT, "push"),
        {_SHA_TITLE: "fix CVE-2024-12345\n"},
        {"build.appstudio.redhat.com/type": "nudge"},
    ),
    "cve_mintmaker_pr_sha_title": _cve_pipelinerun(
        "MintMaker pull request with a CVE id stays on the mintmaker class",
        "konflux-mintmaker-triggered",
        (_PAC_EVENT, "pull_request"),
        {
            _SHA_TITLE: "fix CVE-2024-12345\n",
            _SOURCE_BRANCH: "konflux/mintmaker/openssl/main",
        },
    ),
}

# The hub routes builds carrying the legacy PipelineRun type label.
build = deepcopy(PIPELINERUN_DEFINITIONS["multiplatform_new"])
build["pipelinerun"]["metadata"]["labels"]["pipelines.appstudio.openshift.io/type"] = "build"
build["expected"]["labels"]["kueue.x-k8s.io/queue-name"] = "spoke-pipelines-queue"
build["expected"]["managed_by"] = "kueue.x-k8s.io/multikueue"
PIPELINERUN_DEFINITIONS["multikueue_build_legacy"] = build

for pipeline_key in ("release_managed", "integration_test_push", "multiplatform_new", "internal_pipelinerun_child"):
    local_run = deepcopy(PIPELINERUN_DEFINITIONS[pipeline_key])
    local_run["expected"]["annotations"].pop("kueue.konflux-ci.dev/requests-konflux-release", None)
    # The hub charges one token even for internal-services child runs.
    local_run["expected"]["annotations"]["kueue.konflux-ci.dev/requests-konflux-ci-dev-token"] = "1"
    local_run["expected"]["managed_by"] = None
    PIPELINERUN_DEFINITIONS[f"multikueue_local_{pipeline_key}"] = local_run

prebuilt = deepcopy(PIPELINERUN_DEFINITIONS["multikueue_build_legacy"])
prebuilt["pipelinerun"]["metadata"]["annotations"] = deepcopy(prebuilt["expected"]["annotations"])
prebuilt["pipelinerun"]["metadata"]["labels"].update({
    "kueue.x-k8s.io/prebuilt-workload-name": "test-prebuilt-workload",
    "kueue.x-k8s.io/queue-name": "spoke-pipelines-queue",
    # Deliberately differ from the push event's priority to catch re-evaluation.
    "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
})
prebuilt["expected"] = {"annotations": {}, "labels": {}, "managed_by": None}
PIPELINERUN_DEFINITIONS["multikueue_prebuilt"] = prebuilt

# Configuration combinations that can be applied to any PipelineRun
CONFIG_COMBINATIONS: Dict[str, ConfigCombination] = {
    "development": {
        "name": "Development config",
        "config_file": "components/kueue/rings/ring-0/base/tekton-kueue/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-0/base/tekton-kueue/kustomization.yaml"
    },
    "staging": {
        "name": "Staging config",
        "config_file": "components/kueue/rings/ring-1/base/tekton-kueue/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-1/base/tekton-kueue/kustomization.yaml"
    },
    "staging-kflux-stg-p02": {
        "name": "Staging kflux-stg-p02 config",
        "config_file": "components/kueue/rings/ring-1/kflux-stg-p02/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-1/base/tekton-kueue/kustomization.yaml"
    },
    # Exercise the operator-managed CEL policies with the staging scheduler image.
    "staging-multikueue-hub": {
        "name": "Staging operator-managed Hub config",
        "config_file": "components/kueue/rings/ring-1/base/pipelines-operator/hub/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-1/base/tekton-kueue/kustomization.yaml"
    },
    "staging-multikueue-spoke": {
        "name": "Staging operator-managed Spoke config",
        "config_file": "components/kueue/rings/ring-1/base/pipelines-operator/spoke/tekton-config.yaml",
        "kustomization_file": "components/kueue/rings/ring-1/base/tekton-kueue/kustomization.yaml"
    },
    "production": {
        "name": "Production config",
        # Although this points to the stone-prd-rh01 cluster, it represents the general production config
        "config_file": "components/kueue/rings/ring-3/stone-prd-rh01/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-3/base/tekton-kueue/kustomization.yaml"
    },
    "production-kflux-ocp-p01": {
        "name": "Production OCP config",
        "config_file": "components/kueue/rings/ring-2/kflux-ocp-p01/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-2/base/tekton-kueue/kustomization.yaml"
    },
    "production-stone-prod-p02": {
        "name": "Production p02 config",
        "config_file": "components/kueue/rings/ring-3/stone-prod-p02/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-3/base/tekton-kueue/kustomization.yaml"
    },
    "production-kflux-rhel-p01": {
        "name": "Production RHEL config",
        "config_file": "components/kueue/rings/ring-2/kflux-rhel-p01/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-2/base/tekton-kueue/kustomization.yaml"
    },
    "production-kflux-fedora-01": {
        "name": "Production Fedora config",
        "config_file": "components/kueue/rings/ring-2/kflux-fedora-01/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-2/base/tekton-kueue/kustomization.yaml"
    },
    "production-kflux-lw-p01": {
        "name": "Production Lightwell config",
        "config_file": "components/kueue/rings/ring-2/kflux-lw-p01/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-2/base/tekton-kueue/kustomization.yaml"
    },
    "production-kflux-osp-p01": {
        "name": "Production OSP config",
        "config_file": "components/kueue/rings/ring-2/kflux-osp-p01/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-2/base/tekton-kueue/kustomization.yaml"
    },
    "production-kflux-prd-rh03": {
        "name": "Production RH03 config",
        "config_file": "components/kueue/rings/ring-2/kflux-prd-rh03/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-2/base/tekton-kueue/kustomization.yaml"
    },
    "production-stone-prod-p01": {
        "name": "Production Stone P01 config",
        "config_file": "components/kueue/rings/ring-2/stone-prod-p01/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-2/base/tekton-kueue/kustomization.yaml"
    },
    "production-kflux-prd-rh02": {
        "name": "Production RH02 config (ring-4)",
        "config_file": "components/kueue/rings/ring-4/kflux-prd-rh02/config.yaml",
        "kustomization_file": "components/kueue/rings/ring-4/base/tekton-kueue/kustomization.yaml"
    }
}

# Test combinations: which PipelineRuns to test with which configs
# This creates a cartesian product of PipelineRuns and configs
TEST_COMBINATIONS: Dict[str, TestCombination] = {
    # Test all PipelineRuns with development config (default)
    "multiplatform_new_dev": {
        "pipelinerun_key": "multiplatform_new",
        "config_key": "development"
    },
    "multiplatform_old_dev": {
        "pipelinerun_key": "multiplatform_old",
        "config_key": "development"
    },
    "release_managed_dev": {
        "pipelinerun_key": "release_managed",
        "config_key": "development"
    },
    "release_tenant_dev": {
        "pipelinerun_key": "release_tenant",
        "config_key": "development"
    },
    "mintmaker_dev": {
        "pipelinerun_key": "mintmaker",
        "config_key": "development"
    },
    "integration_test_push_dev": {
        "pipelinerun_key": "integration_test_push",
        "config_key": "development"
    },
    "integration_test_pr_dev": {
        "pipelinerun_key": "integration_test_pr",
        "config_key": "development"
    },
    "default_priority_dev": {
        "pipelinerun_key": "default_priority",
        "config_key": "development"
    },
    "internal_pipelinerun_child_dev": {
        "pipelinerun_key": "internal_pipelinerun_child",
        "config_key": "development"
    },
    "aws_platforms_only_dev": {
        "pipelinerun_key": "aws_platforms_only",
        "config_key": "development"
    },
    "mixed_platforms_excluded_included_dev": {
        "pipelinerun_key": "mixed_platforms_excluded_included",
        "config_key": "development"
    },
    "prefer_new_parameters_dev": {
        "pipelinerun_key": "prefer-new-parameters",
        "config_key": "development"
    },
    "gitlab_merge_request_build_dev": {
        "pipelinerun_key": "gitlab_merge_request_build",
        "config_key": "development"
    },
    "gitlab_merge_request_test_dev": {
        "pipelinerun_key": "gitlab_merge_request_test",
        "config_key": "development"
    },
    "test_test_comment_development": {
        "pipelinerun_key": "test-test-comment",
        "config_key": "development"
    },
    "test_retest_comment_development": {
        "pipelinerun_key": "test-retest-comment",
        "config_key": "development"
    },
    "test_retest_all_comment_development": {
        "pipelinerun_key": "test-retest-all-comment",
        "config_key": "development"
    },
    "test_ok_to_test_comment_development": {
        "pipelinerun_key": "test-ok-to-test-comment",
        "config_key": "development"
    },
    "build_test_comment_development": {
        "pipelinerun_key": "build-test-comment",
        "config_key": "development"
    },
    "build_retest_comment_development": {
        "pipelinerun_key": "build-retest-comment",
        "config_key": "development"
    },
    "build_retest_all_comment_development": {
        "pipelinerun_key": "build-retest-all-comment",
        "config_key": "development"
    },
    "build_ok_to_test_comment_development": {
        "pipelinerun_key": "build-ok-to-test-comment",
        "config_key": "development"
    },
    "multiplatform_new_string_param_dev": {
        "pipelinerun_key": "multiplatform_new_string_param",
        "config_key": "development"
    },
    "multiplatform_new_string_param_staging": {
        "pipelinerun_key": "multiplatform_new_string_param",
        "config_key": "staging"
    },
    "nudging_dev": {
        "pipelinerun_key": "nudge_pipelinerun",
        "config_key": "development"
    },
    "mintmaker_triggered_tenant_dev": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "development"
    },
    "mintmaker_triggered_in_mintmaker_namespace_dev": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "development"
    },
    "tenant_pipelinerun_without_mintmaker_label_dev": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "development"
    },

    # hummingbird chore branch tests (dev config has no special rule, uses default priority)
    "hummingbird_chore_branch_pr_dev": {
        "pipelinerun_key": "hummingbird_chore_branch_pr",
        "config_key": "development"
    },
    "hummingbird_chore_branch_push_dev": {
        "pipelinerun_key": "hummingbird_chore_branch_push",
        "config_key": "development"
    },
    "other_tenant_chore_branch_dev": {
        "pipelinerun_key": "other_tenant_chore_branch",
        "config_key": "development"
    },

    # multiplatform_old edge cases
    "multiplatform_old_no_pipelineSpecTasks": {
        "pipelinerun_key": "multiplatform_old_no_pipelineSpecTasks",
        "config_key": "development"
    },
    "multiplatform_old_empty_pipelineSpecTasks": {
        "pipelinerun_key": "multiplatform_old_empty_pipelineSpecTasks",
        "config_key": "development"
    },

    # Test key PipelineRuns with staging config
    "multiplatform_new_staging": {
        "pipelinerun_key": "multiplatform_new",
        "config_key": "staging"
    },
    "release_managed_staging": {
        "pipelinerun_key": "release_managed",
        "config_key": "staging"
    },
    "integration_test_push_staging": {
        "pipelinerun_key": "integration_test_push",
        "config_key": "staging"
    },
    "mintmaker_staging": {
        "pipelinerun_key": "mintmaker",
        "config_key": "staging"
    },
    "internal_pipelinerun_child_staging": {
        "pipelinerun_key": "internal_pipelinerun_child",
        "config_key": "staging"
    },
    "prefer_new_parameters_staging": {
        "pipelinerun_key": "prefer-new-parameters",
        "config_key": "staging"
    },
    "gitlab_merge_request_staging": {
        "pipelinerun_key": "gitlab_merge_request_build",
        "config_key": "staging"
    },
    "gitlab_merge_request_test_staging": {
        "pipelinerun_key": "gitlab_merge_request_test",
        "config_key": "staging"
    },
    "test_test_comment_staging": {
        "pipelinerun_key": "test-test-comment",
        "config_key": "staging"
    },
    "test_retest_comment_staging": {
        "pipelinerun_key": "test-retest-comment",
        "config_key": "staging"
    },
    "test_retest_all_comment_staging": {
        "pipelinerun_key": "test-retest-all-comment",
        "config_key": "staging"
    },
    "test_ok_to_test_comment_staging": {
        "pipelinerun_key": "test-ok-to-test-comment",
        "config_key": "staging"
    },
    "build_test_comment_staging": {
        "pipelinerun_key": "build-test-comment",
        "config_key": "staging"
    },
    "build_retest_comment_staging": {
        "pipelinerun_key": "build-retest-comment",
        "config_key": "staging"
    },
    "build_retest_all_comment_staging": {
        "pipelinerun_key": "build-retest-all-comment",
        "config_key": "staging"
    },
    "build_ok_to_test_comment_staging": {
        "pipelinerun_key": "build-ok-to-test-comment",
        "config_key": "staging"
    },
    "nudging_staging": {
        "pipelinerun_key": "nudge_pipelinerun",
        "config_key": "staging"
    },
    "mintmaker_triggered_tenant_staging": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "staging"
    },
    "mintmaker_triggered_in_mintmaker_namespace_staging": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "staging"
    },
    "tenant_pipelinerun_without_mintmaker_label_staging": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "staging"
    },

    # Test key PipelineRuns with production config
    "multiplatform_new_production": {
        "pipelinerun_key": "multiplatform_new",
        "config_key": "production",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "2"
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },
    "release_managed_production": {
        "pipelinerun_key": "release_managed",
        "config_key": "production",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }
    },
    "mintmaker_production": {
        "pipelinerun_key": "mintmaker",
        "config_key": "production",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-mintmaker": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-dependency-update"
            }
        }
    },
    "internal_pipelinerun_child_production": {
        "pipelinerun_key": "internal_pipelinerun_child",
        "config_key": "production",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }

    },
    "prefer_new_parameters_production": {
        "pipelinerun_key": "prefer-new-parameters",
        "config_key": "production",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "2",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build",
            }
        }
    },
    "gitlab_merge_request_production": {
        "pipelinerun_key": "gitlab_merge_request_build",
        "config_key": "production",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
            }
        }
    },
    "gitlab_merge_request_test_production": {
        "pipelinerun_key": "gitlab_merge_request_test",
        "config_key": "production",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-test",
            }
        }
    },
    "nudging_production": {
        "pipelinerun_key": "nudge_pipelinerun_prod",
        "config_key": "production",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "build.appstudio.redhat.com/type": "nudge",
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-nudge"
            }
        }
    },
    "mintmaker_triggered_tenant_production": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production"
    },
    "tenant_pipelinerun_without_mintmaker_label_production": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production"
    },

    # Test key PipelineRuns with production kflux-ocp-p01 config
    "multiplatform_new_production-kflux-ocp-p01": {
        "pipelinerun_key": "multiplatform_new",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "2"
            },
            "labels": {
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build",
                "kueue.x-k8s.io/queue-name": "pipelines-queue", 
                "pipelinesascode.tekton.dev/event-type": "push"
            }
        }
    },
    "release_managed_production-kflux-ocp-p01": {
        "pipelinerun_key": "release_managed",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-konflux-release": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }
    },
    "mintmaker_production-kflux-ocp-p01": {
        "pipelinerun_key": "mintmaker",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-mintmaker": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-dependency-update"
            }
        }
    },
    "internal_pipelinerun_child_production-kflux-ocp-p01": {
        "pipelinerun_key": "internal_pipelinerun_child",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {},
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }
    },
    "prefer_new_parameters_production-kflux-ocp-p01": {
        "pipelinerun_key": "prefer-new-parameters",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "2",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build",
            }
        }
    },
    "nudging_kflux-ocp-p01": {
        "pipelinerun_key": "nudge_pipelinerun",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "build.appstudio.redhat.com/type": "nudge",
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-nudge"
            }
        }
    },


    # Example: Test the same PipelineRun with different configs to show reusability
    "user-specific-priority_and_mixed_platforms_production-kflux-ocp-p01": {
        "pipelinerun_key": "user-specific-priority",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-linux-ppc64le": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-darwin-amd64": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "3"
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-user-specific"
            }
        }
    },

    # Test OCP stage/prod priority assignment (only on OCP cluster)
    "ocp_prod_release_production-kflux-ocp-p01": {
        "pipelinerun_key": "ocp_prod_release",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-prod-release"
            }
        }
    },
    "ocp_stage_release_production-kflux-ocp-p01": {
        "pipelinerun_key": "ocp_stage_release",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-stage-release"
            }
        }
    },

    "gitlab_merge_request_production-kflux-ocp-p01": {
        "pipelinerun_key": "gitlab_merge_request_build",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-build",
            }
        }
    },
    "gitlab_merge_request_test_production-kflux-ocp-p01": {
        "pipelinerun_key": "gitlab_merge_request_test",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-test",
            }
        }
    },
    "mintmaker_triggered_tenant_production-kflux-ocp-p01": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production-kflux-ocp-p01"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production-kflux-ocp-p01": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production-kflux-ocp-p01"
    },
    "tenant_pipelinerun_without_mintmaker_label_production-kflux-ocp-p01": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production-kflux-ocp-p01"
    },

    "multiplatform_new_string_param_production": {
        "pipelinerun_key": "multiplatform_new_string_param",
        "config_key": "production",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/validation-error": "build-platforms parameter must be an array of platform strings, got a non-array value",
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },
    "multiplatform_new_string_param_production-kflux-ocp-p01": {
        "pipelinerun_key": "multiplatform_new_string_param",
        "config_key": "production-kflux-ocp-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/validation-error": "build-platforms parameter must be an array of platform strings, got a non-array value",
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },
    "multiplatform_new_string_param_production-kflux-rhel-p01": {
        "pipelinerun_key": "multiplatform_new_string_param",
        "config_key": "production-kflux-rhel-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/validation-error": "build-platforms parameter must be an array of platform strings, got a non-array value",
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },
    "multiplatform_new_string_param_production-stone-prod-p02": {
        "pipelinerun_key": "multiplatform_new_string_param",
        "config_key": "production-stone-prod-p02",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/validation-error": "build-platforms parameter must be an array of platform strings, got a non-array value",
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },

    # limit PLRs on p02
    "release_tenant_production_stone_prod_p02": {
        "pipelinerun_key": "release_tenant",
        "config_key": "production-stone-prod-p02",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-konflux-release": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-tenant-release"
            }
        }
    },
    "release_managed_production_stone_prod_p02": {
        "pipelinerun_key": "release_managed",
        "config_key": "production-stone-prod-p02",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-konflux-release": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }
    },
    "internal_pipelinerun_child_production_stone_prod_p02": {
        "pipelinerun_key": "internal_pipelinerun_child",
        "config_key": "production-stone-prod-p02",
        "expected": {
            "annotations": {},
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }
    },
    "mintmaker_triggered_tenant_production-stone-prod-p02": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production-stone-prod-p02"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production-stone-prod-p02": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production-stone-prod-p02"
    },
    "tenant_pipelinerun_without_mintmaker_label_production-stone-prod-p02": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production-stone-prod-p02"
    },

    # Test key PipelineRuns with production kflux-rhel-p01 config
    "multiplatform_new_production-kflux-rhel-p01": {
        "pipelinerun_key": "multiplatform_new",
        "config_key": "production-kflux-rhel-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-linux-amd64": "1",
                "kueue.konflux-ci.dev/requests-linux-arm64": "1",
                "kueue.konflux-ci.dev/requests-linux-s390x": "1",
                "kueue.konflux-ci.dev/requests-aws-ip": "2"
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-post-merge-build"
            }
        }
    },
    "release_managed_production-kflux-rhel-p01": {
        "pipelinerun_key": "release_managed",
        "config_key": "production-kflux-rhel-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
                "kueue.konflux-ci.dev/requests-konflux-release": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }
    },
    "internal_pipelinerun_child_production-kflux-rhel-p01": {
        "pipelinerun_key": "internal_pipelinerun_child",
        "config_key": "production-kflux-rhel-p01",
        "expected": {
            "annotations": {},
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-release"
            }
        }
    },
    "nudging_production-kflux-rhel-p01": {
        "pipelinerun_key": "nudge_pipelinerun_prod",
        "config_key": "production-kflux-rhel-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "build.appstudio.redhat.com/type": "nudge",
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-nudge"
            }
        }
    },
    "gitlab_merge_request_test_production-kflux-rhel-p01": {
        "pipelinerun_key": "gitlab_merge_request_test",
        "config_key": "production-kflux-rhel-p01",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-pre-merge-test",
            }
        }
    },
    "mintmaker_triggered_tenant_production-kflux-rhel-p01": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production-kflux-rhel-p01"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production-kflux-rhel-p01": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production-kflux-rhel-p01"
    },
    "tenant_pipelinerun_without_mintmaker_label_production-kflux-rhel-p01": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production-kflux-rhel-p01"
    },

    # kflux-fedora-01 mintmaker tests
    "mintmaker_triggered_tenant_production-kflux-fedora-01": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production-kflux-fedora-01"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production-kflux-fedora-01": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production-kflux-fedora-01"
    },
    "tenant_pipelinerun_without_mintmaker_label_production-kflux-fedora-01": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production-kflux-fedora-01"
    },

    # kflux-lw-p01 mintmaker tests
    "mintmaker_triggered_tenant_production-kflux-lw-p01": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production-kflux-lw-p01"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production-kflux-lw-p01": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production-kflux-lw-p01"
    },
    "tenant_pipelinerun_without_mintmaker_label_production-kflux-lw-p01": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production-kflux-lw-p01"
    },

    # kflux-osp-p01 mintmaker tests
    "mintmaker_triggered_tenant_production-kflux-osp-p01": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production-kflux-osp-p01"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production-kflux-osp-p01": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production-kflux-osp-p01"
    },
    "tenant_pipelinerun_without_mintmaker_label_production-kflux-osp-p01": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production-kflux-osp-p01"
    },

    # kflux-prd-rh03 mintmaker tests
    "mintmaker_triggered_tenant_production-kflux-prd-rh03": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production-kflux-prd-rh03"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production-kflux-prd-rh03": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production-kflux-prd-rh03"
    },
    "tenant_pipelinerun_without_mintmaker_label_production-kflux-prd-rh03": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production-kflux-prd-rh03"
    },

    # kflux-prd-rh03 hummingbird chore branch tests
    "hummingbird_chore_branch_pr_production-kflux-prd-rh03": {
        "pipelinerun_key": "hummingbird_chore_branch_pr",
        "config_key": "production-kflux-prd-rh03",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-hummingbird-automation"
            }
        }
    },
    "hummingbird_chore_branch_push_production-kflux-prd-rh03": {
        "pipelinerun_key": "hummingbird_chore_branch_push",
        "config_key": "production-kflux-prd-rh03",
        "expected": {
            "annotations": {
                "kueue.konflux-ci.dev/requests-konflux-ci-dev-token": "1",
            },
            "labels": {
                "kueue.x-k8s.io/queue-name": "pipelines-queue",
                "kueue.x-k8s.io/priority-class": "konflux-hummingbird-automation"
            }
        }
    },
    "other_tenant_chore_branch_production-kflux-prd-rh03": {
        "pipelinerun_key": "other_tenant_chore_branch",
        "config_key": "production-kflux-prd-rh03",
    },

    # kflux-prd-rh02 mintmaker tests (ring-4)
    "mintmaker_triggered_tenant_production-kflux-prd-rh02": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production-kflux-prd-rh02"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production-kflux-prd-rh02": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production-kflux-prd-rh02"
    },
    "tenant_pipelinerun_without_mintmaker_label_production-kflux-prd-rh02": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production-kflux-prd-rh02"
    },

    # stone-prod-p01 mintmaker tests
    "mintmaker_triggered_tenant_production-stone-prod-p01": {
        "pipelinerun_key": "mintmaker_triggered_tenant_pipelinerun",
        "config_key": "production-stone-prod-p01"
    },
    "mintmaker_triggered_in_mintmaker_namespace_production-stone-prod-p01": {
        "pipelinerun_key": "mintmaker_triggered_in_mintmaker_namespace",
        "config_key": "production-stone-prod-p01"
    },
    "tenant_pipelinerun_without_mintmaker_label_production-stone-prod-p01": {
        "pipelinerun_key": "tenant_pipelinerun_without_mintmaker_label",
        "config_key": "production-stone-prod-p01"
    },
}

# Dev, ring-1, ring-2 and ring-3 configs select the CVE class. Later production rings
# keep the previous priority chain until this change is promoted.
# Provider-specific title shapes are checked on the development config.
_CVE_CONFIGS = (
    "development",
    "staging",
    "staging-kflux-stg-p02",
    "staging-multikueue-hub",
    "production-kflux-fedora-01",
    "production-kflux-lw-p01",
    "production-kflux-osp-p01",
    "production-kflux-rhel-p01",
    "production-stone-prod-p01",
    "production-kflux-prd-rh03",
    "production-kflux-ocp-p01",
    "production",
    "production-stone-prod-p02",
)
_CVE_SMOKE = (
    "cve_push_sha_title",
    "cve_push_security_fix",
    "cve_pr_git_title",
    "cve_test_push_sha_title",
    "cve_push_four_digit",
    "cve_push_short_sequence",
)
_CVE_DEV_ONLY = (
    "cve_push_github_merge_body",
    "cve_push_gitlab_git_title",
    "cve_push_gitlab_sha_only",
    "cve_push_gitlab_git_title_true",
    "cve_pr_sha_title",
    "cve_push_bump_openssl",
    "cve_push_no_title",
    "cve_push_lowercase",
    "cve_merge_request_sha_title",
    "cve_retest_comment_sha_title",
    "cve_nudge_sha_title",
)
for _config_key in _CVE_CONFIGS:
    for _case in _CVE_SMOKE:
        TEST_COMBINATIONS[f"{_case}__{_config_key}"] = {
            "pipelinerun_key": _case,
            "config_key": _config_key,
        }
for _case in _CVE_DEV_ONLY:
    TEST_COMBINATIONS[f"{_case}__development"] = {
        "pipelinerun_key": _case,
        "config_key": "development",
    }
# Ring 1 and ring 2 have the GitLab Push, merge-queue, and pushed-commit
# comment rules. Development keeps the previous event matching until that
# is promoted. kflux-ocp-p01 classifies retest comments only.
_CVE_RING1_CONFIGS = (
    "staging",
    "staging-kflux-stg-p02",
    "staging-multikueue-hub",
)
_CVE_RING2_CONFIGS = (
    "production-kflux-fedora-01",
    "production-kflux-lw-p01",
    "production-kflux-osp-p01",
    "production-kflux-rhel-p01",
    "production-stone-prod-p01",
    "production-kflux-prd-rh03",
    "production-kflux-ocp-p01",
)
_CVE_RING3_CONFIGS = (
    "production",
    "production-stone-prod-p02",
)
_CVE_OCP_EXCLUDED_CASES = (
    "cve_commit_comment_sha_title",
    "cve_pr_comment_sha_title",
    "commit_comment_plain",
    "pr_comment_plain",
    "cve_ok_to_test_matching_branches",
)
_CVE_RING1_CASES = (
    "cve_gitlab_push_sha_title",
    "cve_gitlab_push_no_match",
    "cve_gitlab_push_queue_prefix",
    "gitlab_push_queue_prefix_plain",
    "cve_gitlab_push_queue_refs_heads",
    "gitlab_push_queue_refs_heads_plain",
    "cve_merge_queue_push",
    "merge_queue_push_plain",
    "cve_merge_queue_push_refs_heads",
    "merge_queue_push_refs_heads_plain",
    "cve_merge_queue_retest",
    "merge_queue_retest_plain",
    "cve_merge_queue_retest_refs_heads",
    "merge_queue_retest_refs_heads_plain",
    "cve_push_refs_heads_main",
    "push_main_plain",
    "cve_commit_retest_sha_title",
    "commit_retest_plain",
    "cve_fork_retest_same_branch",
    "fork_retest_same_branch_plain",
    "cve_retest_same_branch_ambiguous",
    "retest_same_branch_ambiguous_plain",
    "cve_retest_inner_refs_distinct",
    "retest_inner_refs_distinct_plain",
    "cve_retest_inner_refs_match",
    "retest_inner_refs_match_plain",
    "cve_retest_comment_sha_title",
    "cve_commit_comment_sha_title",
    "cve_pr_comment_sha_title",
    "commit_comment_plain",
    "pr_comment_plain",
    "cve_ok_to_test_matching_branches",
)
for _config_key in _CVE_RING1_CONFIGS:
    for _case in _CVE_RING1_CASES:
        TEST_COMBINATIONS[f"{_case}__{_config_key}"] = {
            "pipelinerun_key": _case,
            "config_key": _config_key,
        }
for _config_key in _CVE_RING2_CONFIGS:
    for _case in _CVE_RING1_CASES:
        if _config_key == "production-kflux-ocp-p01" and _case in _CVE_OCP_EXCLUDED_CASES:
            continue
        TEST_COMBINATIONS[f"{_case}__{_config_key}"] = {
            "pipelinerun_key": _case,
            "config_key": _config_key,
        }
for _config_key in _CVE_RING3_CONFIGS:
    for _case in _CVE_RING1_CASES:
        TEST_COMBINATIONS[f"{_case}__{_config_key}"] = {
            "pipelinerun_key": _case,
            "config_key": _config_key,
        }
# The mintmaker source-branch rule is evaluated before the CVE rule, so a
# tenant pull request from konflux/mintmaker/ keeps that lower class even
# when the title contains a CVE id. kflux-hub-stg-01 and kflux-stg-p02 have
# no mintmaker-triggered branch.
_MINTMAKER_CVE_CONFIGS = tuple(
    key for key in CONFIG_COMBINATIONS if key not in ("staging-multikueue-hub", "staging-kflux-stg-p02")
)
for _config_key in _MINTMAKER_CVE_CONFIGS:
    TEST_COMBINATIONS[f"cve_mintmaker_pr_sha_title__{_config_key}"] = {
        "pipelinerun_key": "cve_mintmaker_pr_sha_title",
        "config_key": _config_key,
    }

for pipeline_key in (
    "multikueue_build_legacy",
    "multikueue_local_release_managed",
    "multikueue_local_integration_test_push",
    "multikueue_local_multiplatform_new",
    "multikueue_local_internal_pipelinerun_child",
):
    TEST_COMBINATIONS[pipeline_key] = {
        "pipelinerun_key": pipeline_key,
        "config_key": "staging-multikueue-hub",
    }
TEST_COMBINATIONS["multikueue_prebuilt"] = {
    "pipelinerun_key": "multikueue_prebuilt",
    "config_key": "staging-multikueue-spoke",
}
TEST_COMBINATIONS["multikueue_direct_spoke"] = {
    "pipelinerun_key": "multikueue_local_multiplatform_new",
    "config_key": "staging-multikueue-spoke",
}

class TektonKueueMutationTest(unittest.TestCase):
    """Test suite for tekton-kueue CEL expression mutations."""

    @classmethod
    def setUpClass(cls):
        """Set up test class - check prerequisites and pre-process configs."""
        cls.processed_configs = check_prerequisites(should_print=False)
        cls.repo_root = Path(__file__).parent.parent
        print("Prerequisites validated for all tests.")

    def run_mutation_test(self, test_combination: TestCombination) -> Dict[str, Any]:
        """Run a single mutation test and return results."""
        # Get pre-processed configuration
        config_key = test_combination["config_key"]
        test_config = self.processed_configs[config_key]

        # Get the PipelineRun definition
        pipelinerun_key = test_combination["pipelinerun_key"]
        pipelinerun_data = PIPELINERUN_DEFINITIONS[pipelinerun_key]
        if "expected" in test_combination and test_combination["expected"] is not None:
            pipelinerun_data["expected"] = test_combination["expected"]

        pipelinerun = pipelinerun_data["pipelinerun"]

        with tempfile.TemporaryDirectory() as temp_dir:
            # Write the config file
            config_path = Path(temp_dir) / "config.yaml"
            pipelinerun_path = Path(temp_dir) / "pipelinerun.yaml"

            contents = test_config.config_file.read_text()
            config = yaml.safe_load(contents)
            if config.get("kind") == "TektonConfig":
                contents = yaml.safe_dump(config["spec"]["kueue"]["config.yaml"], sort_keys=False)
            config_path.write_text(contents)

            # Write the PipelineRun
            with open(pipelinerun_path, 'w') as f:
                yaml.dump(pipelinerun, f, default_flow_style=False)

            # Set proper permissions
            os.chmod(config_path, 0o644)
            os.chmod(pipelinerun_path, 0o644)
            os.chmod(temp_dir, 0o755)

            # Run the mutation with test-specific image
            cmd = [
                "podman", "run", "--rm",
                "-v", f"{temp_dir}:/workspace:z",
                test_config.image,
                "mutate",
                "--pipelinerun-file", "/workspace/pipelinerun.yaml",
                "--config-dir", "/workspace"
            ]

            result = subprocess.run(cmd, capture_output=True, text=True)

            if result.returncode != 0:
                self.fail(f"Mutation failed: {result.stderr}")

            # Parse the mutated PipelineRun
            try:
                mutated = yaml.safe_load(result.stdout)
            except yaml.YAMLError as e:
                self.fail(f"Failed to parse mutated YAML: {e}")

            return mutated

    def validate_mutation_result(self, test_key: str, test_combination: TestCombination) -> None:
        """Helper method to validate mutation results."""
        with self.subTest(test=test_key):
            # Get pre-processed configuration for logging
            config_key = test_combination["config_key"]
            test_config = self.processed_configs[config_key]
            print(f"Running test '{test_key}' with config: {test_config.config_file}, image: {test_config.image}")

            mutated = self.run_mutation_test(test_combination)

            # Get expected results from the PipelineRun definition
            pipelinerun_key = test_combination["pipelinerun_key"]
            pipelinerun_data = PIPELINERUN_DEFINITIONS[pipelinerun_key]
            expected = pipelinerun_data["expected"]

            original_metadata = pipelinerun_data["pipelinerun"].get("metadata", {})
            original_annotations = original_metadata.get("annotations", {}) or {}
            original_labels = original_metadata.get("labels", {}) or {}

            # Check annotations (full equality vs original + expected)
            annotations = mutated.get("metadata", {}).get("annotations", {})
            expected_annotations = expected["annotations"]
            expected_annotations_full = {**original_annotations, **expected_annotations}
            self.assertDictEqual(
                annotations,
                expected_annotations_full,
                f"Annotations mismatch; expected {expected_annotations_full}, got {annotations}"
            )

            # Check labels (full equality vs original + expected)
            labels = mutated.get("metadata", {}).get("labels", {})
            expected_labels = expected["labels"]
            expected_labels_full = {**original_labels, **expected_labels}
            self.assertDictEqual(
                labels,
                expected_labels_full,
                f"Labels mismatch; expected {expected_labels_full}, got {labels}"
            )
            if "managed_by" in expected:
                self.assertEqual(mutated.get("spec", {}).get("managedBy"), expected["managed_by"])

    def test_all_mutations(self):
        """Test all tekton-kueue mutation scenarios."""
        for test_key, test_combination in TEST_COMBINATIONS.items():
            self.validate_mutation_result(test_key, test_combination)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Test tekton-kueue CEL expressions")
    parser.add_argument("--check-setup", action="store_true",
                       help="Check if prerequisites are met and show configuration")
    parser.add_argument("--verbose", "-v", action="store_true",
                       help="Run tests with verbose output")

    # Parse known args to allow unittest args to pass through
    args, unknown = parser.parse_known_args()

    if args.check_setup:
        try:
            processed_configs = check_prerequisites(should_print=True)
        except Exception as e:
            print(f"✗ {e}")
            sys.exit(1)

        print("\n✅ All prerequisites met! Ready to run tests.")
        print("Run: python hack/test-tekton-kueue-config.py")
        print("\nNote: Tests will FAIL (not skip) if any prerequisites are missing.")

    else:
        # Run unittest with remaining args
        verbosity = 2 if args.verbose else 1
        sys.argv = [sys.argv[0]] + unknown
        unittest.main(verbosity=verbosity)
