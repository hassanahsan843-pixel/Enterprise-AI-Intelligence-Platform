# 0002: SeaweedFS for local object storage

**Status:** accepted

**Context:** The plan named MinIO. Its container images could not be pulled from Docker Hub
or Quay when the stack was built.

**Decision:** Use the SeaweedFS S3 gateway (Apache 2.0) for local development, pinned to 4.57.
Cloud environments still use managed S3-compatible storage.

**Consequences:** Application code only uses the S3 API, so the backend can be swapped by
configuration. Features that differ between S3 implementations (object lock, bucket
policies, server-side encryption) must be verified against the production store.
