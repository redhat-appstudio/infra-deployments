# Dev backup overlay notes

This dev backup overlay runs its own in-cluster S3 endpoint for the Velero `velero` bucket: a single-replica, PVC-backed [VersityGW](https://github.com/versity/versitygw) deployed from its Helm chart (`versitygw/`). It does not depend on any other component.

Notes:
- This overlay includes a `Schedule` to preserve the same backup template / exclusions used by staging and production.
- In development, the `Schedule` is paused so it does not create recurring backups.
- The credentials in `backup-s3-credentials.yaml` are dev-only credentials for the ephemeral in-cluster VersityGW bucket. `versitygw/versitygw-credentials.yaml` must hold the same values.
