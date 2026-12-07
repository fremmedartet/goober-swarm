# Benchmark sandbox image contract

The orchestrator never builds or downloads an execution image. An operator must provision
an image using a trusted, reproducible build process, retain the resulting immutable image
archive, and extract its root filesystem using a trusted process. Candidate/model code
must not modify either artifact.

## Version 1 manifest

Store a UTF-8 JSON manifest beside the immutable image archive. The exact accepted keys
are shown below; unknown or missing keys are rejected.

```json
{
  "manifest_version": 1,
  "image_id": "goober-python-fixture-v1",
  "architecture": "x86_64",
  "artifact_sha256": "replace-with-64-lowercase-hexadecimal-sha256-characters",
  "runtime_executables": ["/usr/bin/python3"]
}
```

Replace the digest placeholder with the SHA-256 digest of the exact archive bytes. The
architecture must match the host architecture reported by Python's `platform.machine()`.
The extracted rootfs must contain real, non-symlink `/proc` and `/dev` directories and
each listed executable must be a regular executable file, not a symlink. Bubblewrap must
be installed when required by the caller.

Use `validate_sandbox_manifest(manifest_path, artifact_path, rootfs)` before constructing
a `RestrictedExecutor`. A successful report means only that the manifest schema, archive
digest, architecture, required paths, and bubblewrap presence passed these checks. It
does **not** establish publisher identity, image provenance, absence of malicious files,
dynamic-linker completeness, kernel hardening, or end-to-end sandbox security. Those need
a separately reviewed build pipeline, trusted digest distribution/signing, and runtime
integration tests. Never treat a manifest supplied by an untrusted model/provider as trust.

The validator is read-only: it does not fetch, unpack, execute, or mutate the archive or
root filesystem. Keep the image archive and extracted rootfs immutable and provision
fresh, empty workspaces for every benchmark invocation.

## Orchestrator diagnostics and executor construction

Configure these environment variables to enable readiness diagnostics:

- `GOOBER_SANDBOX_MANIFEST`: path to the version-1 JSON manifest.
- `GOOBER_SANDBOX_ARTIFACT`: path to the exact immutable archive hashed by the manifest.
- `GOOBER_SANDBOX_ROOTFS`: path to the trusted, already-extracted root filesystem.

The read-only `GET /api/sandbox/readiness` endpoint reports whether the image is configured
and structurally ready. It intentionally does not return host filesystem paths. Missing
configuration is reported as not ready, not as success.

For execution code, construct the runner with
`RestrictedExecutor.from_manifest(rootfs, manifest_path, artifact_path)`. This factory
validates the manifest before returning an executor and restricts `argv[0]` to the exact
runtime executable paths listed in the validated manifest. The ordinary constructor
remains available for existing low-level tests and controlled callers; production
benchmark orchestration must use the manifest-gated factory.

A passing readiness check is not a substitute for an audited image build, trusted
manifest distribution/signing, and runtime isolation testing. No benchmark or model
execution is enabled merely by configuring these paths.
