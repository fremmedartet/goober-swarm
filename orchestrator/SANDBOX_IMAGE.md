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


## Deterministic sandbox smoke test

After readiness reports `ready: true`, an operator may call
`POST /api/sandbox/self-test`. This runs one fixed `/usr/bin/python3 -I -c`
program through `RestrictedExecutor.from_manifest`, with a five-second timeout,
a 1 KiB output cap, no input, and a fresh temporary empty workspace that is
removed after the run. The endpoint returns only pass/fail metadata and never
returns process output or host paths.

The smoke test checks interpreter startup and the configured bubblewrap invocation.
It does not invoke a model/provider, consume credentials or quota, assess model
quality, validate arbitrary candidate code, or establish a complete hostile-code
security boundary. It is intentionally not written to the model benchmark history.


## Fixture-only batch check

`POST /api/sandbox/fixture-check` runs one fixed, no-input interpreter fixture
for each of the ten benchmark case IDs. Every case gets a separately constructed
manifest-validated executor and a fresh empty temporary workspace; each process
has a five-second timeout and 1 KiB output cap. The response contains only case
IDs and pass/fail/cleanup flags.

This validates repeatable sandbox invocation and per-case workspace lifecycle.
It deliberately does **not** execute the benchmark prompts, evaluate model
quality, call providers, consume quota, or write to benchmark history. A passing
result is sandbox plumbing evidence only—not a model score or proof of complete
hostile-code isolation.

## Synthetic benchmark fixtures and adjudication

`GET /api/benchmarks/fixtures` returns the versioned, bounded synthetic input catalog
for all ten stable benchmark case IDs. The payloads are small examples authored for
the benchmark; they do not contain repository files, credentials, downloaded content,
or executable programs. Each fixture includes a list of rubric check identifiers.

`benchmark_fixtures.validate_adjudications(items)` defines the metadata-only
adjudication boundary. It accepts one to ten unique known case IDs, four explicit
boolean outcome fields, and at most eight unique evidence codes from a fixed allowlist.
Unknown fields—including response text, free-form evidence, prompts, and tool output—
are rejected. This function validates adjudication shape only; it does not judge
answers or prove that claimed tests ran. A trusted external evaluator must supply
the outcome booleans and separately measured latency/cost before a caller may use
`BenchmarkRunner.record_run`.

The fixture catalog and adjudication validator do not call providers, execute candidate
code, spend credits, write benchmark history, verify models, or trigger promotion.



### Adjudication-to-history bridge

`benchmark.record_adjudicated_run(runner, model_id, adjudications, measurements, ...)` joins
the metadata-only adjudications to a separate measurement list. Both lists must contain
the exact same unique case IDs. Measurement objects accept only a case ID, latency,
cost, and optional non-negative token/quota counters; the existing recorder continues
to enforce explicit cost and runtime ceilings (zero cost by default).

Evidence codes are checked against the fixed allowlist, then discarded. Benchmark
history stores only the four outcome booleans and numeric measurements. The bridge
does not run an evaluator, verify evidence, call a provider, execute a model, or
promote a model. Its caller must be a trusted external evaluator/measurement source;
recorded results remain human/adjudicator-supplied metrics, not automatic quality claims.


## Provisioned VM runtime and seccomp validation

After installing the trusted image and configuring the service's delegated cgroup-v2
root, run the operator validation as the same Unix identity and with the same environment
as the orchestrator service. The image manifest must explicitly allow both
`/usr/bin/python3` and `/usr/bin/node`; provision Node in the image and update the
manifest/archive digest through the trusted image build process if it is not present.

```sh
sudo -u aiuser -H env \
  GOOBER_SANDBOX_MANIFEST=/path/to/manifest.json \
  GOOBER_SANDBOX_ARTIFACT=/path/to/image.tar \
  GOOBER_SANDBOX_ROOTFS=/path/to/rootfs \
  GOOBER_SANDBOX_CGROUP_ROOT=/sys/fs/cgroup/system.slice/ai-orchestrator.service \
  /usr/bin/python3 /mnt/orchestrator/orchestrator/validate_sandbox_vm.py
```

The script constructs the production `RestrictedExecutor.from_manifest` and runs
three independent commands, each with a fresh temporary workspace and the normal
cgroup, launcher, Bubblewrap, namespace, and seccomp path:

- Python starts a child interpreter and a thread.
- Python invokes the host-ABI `ptrace(PTRACE_TRACEME)` syscall and requires
  `EPERM` from the installed seccomp filter.
- Node starts a child Node process and a worker thread.

It prints only case identifiers and pass/fail flags; command output and host paths
are not returned. Exit status is zero only when all checks pass. A setup error,
missing Node runtime allowlist entry, unsupported syscall ABI, unavailable cgroup
delegation, or any failed workload is a failure—not a skip. Run this only on a
disposable/provisioned test VM with the intended image; it does not change the
image or service configuration.

This check is evidence for these specific runtime paths, not a general sandbox
escape assessment. It does not validate network egress, AppArmor policy, hostile
workloads beyond the listed probes, or production readiness by itself.


### Goober Scout safety gates

Goober Scout imports public catalogue entries as untrusted candidates. A model-name suffix such as `:free`, catalogue pricing hints, and a successful reachability probe are not proof of provider terms, recurring pricing, or model quality. Consequently, `auto` mode currently remains approval-gated: it records why auto-approval was blocked and leaves candidates proposed until trusted pricing/terms verification and a passing benchmark are connected. This is intentional fail-closed behaviour; it does not claim that automatic registration is production-ready.

Discovery scans are serialized across manual and scheduled triggers. State is written using a same-directory temporary file, fsync, atomic replacement, and directory fsync so interruption cannot leave a partially truncated configuration/state document. A persistence error is surfaced rather than silently reported as a successful save.
