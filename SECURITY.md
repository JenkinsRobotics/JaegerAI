# Security policy

Report suspected vulnerabilities privately through GitHub's private
security-advisory workflow for **JenkinsRobotics/JaegerAI** (Security tab ->
Report a vulnerability). Do not include credentials, user data, or an active
exploit in a public issue or pull request.

Trust domains, capability promotion, attachments, and agent-to-agent
boundaries are documented in
[docs/architecture/THREAT_MODEL.md](docs/architecture/THREAT_MODEL.md).
Automated security & authority suites run in `./jaeger verify ci` and
`dev/scripts/run_tests.sh --security`.

## Supported versions

| Version / Branch | Supported | Notes |
| --- | --- | --- |
| `0.0.9-dev` | Yes | Active development branch; receives all security fixes |
| `0.0.8` | Security fixes via upgrade | Upgrade to `0.0.9-dev` / latest release before reproducing |
| `< 0.0.8` | No | Unsupported historical revisions |

## Reporting & response expectations

- Submit a private GitHub Security Advisory with reproduction steps, affected
  package/component, and impact assessment.
- Jenkins Robotics maintainers aim to acknowledge private reports promptly,
  validate reproduction in an isolated environment, and coordinate disclosure
  after a verified fix is ready.
- Do not test against systems or data you do not own.

## Audited dependency exception

As of 2026-08-27, `llama-cpp-python` requires `diskcache`, whose latest
release (5.6.3) is covered by CVE-2025-69872 / PYSEC-2026-2447. The advisory
requires an attacker to write a malicious pickle into a DiskCache directory
that the victim later reads, and no patched DiskCache release exists.

Jaeger does not instantiate `llama_cpp.LlamaDiskCache` or otherwise use
DiskCache's pickle-backed cache. The package is present only as a transitive
requirement of the default local-model backend, so the vulnerable
deserialization path is not reachable in the shipped configuration. CI keeps
the advisory as one explicit exception while failing on every other known
dependency vulnerability. Remove the exception when either dependency ships
a patched release, or before enabling a disk-backed llama.cpp prompt cache.

References:

- https://github.com/advisories/GHSA-w8v5-vhqr-4h9v
- https://pypi.org/project/diskcache/

## Linux code-sandbox prerequisite

`run_python` and `execute_with_tools` require Bubblewrap on Linux. Jaeger
probes Bubblewrap's user, network, and IPC namespace support before executing
untrusted code and fails closed when the host policy blocks any boundary. It
never silently falls back to an unsandboxed Python process.

The Linux mount namespace begins empty. Jaeger mounts only the Python/system
runtime read-only and the selected workspace and private scratch directory
writable; it does not bind the host root or `/proc` into the sandbox.

Ubuntu hosts with AppArmor's unprivileged-user-namespace restriction enabled
need a targeted policy that permits the system Bubblewrap binary to create its
namespaces while stripping capabilities from the child. The upstream
`bwrap-userns-restrict` profile is designed for that purpose. Prefer such a
targeted policy over globally disabling AppArmor namespace mediation.
