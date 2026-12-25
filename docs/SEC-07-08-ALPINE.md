# SEC-07–08: Alpine experiment

Status: **NO-GO until native results reviewed**. Base PR #17:
`5acf50e241b32584f0c4bee793d91630435ebcb2`.

The default Dockerfile remains Debian. Dockerfile.alpine is a separate
experiment; no registry credentials, deployment, tags or main changes.
Both images run identical source, Python dependencies, patched Pillow,
minimal pipe-only FFmpeg and offline regressions. Alpine uses the native
musl libraries and upstream distro rlottie ABI (librlottie.so.0).
The Alpine FFmpeg package is locally signed with an ephemeral build key;
its actual source is the identical Debian source with Debian patches, not
Alpine's distro FFmpeg. Both corresponding-source archives are checked.
An Alpine package scanner cannot reliably map this custom package to
Debian advisories; the comparison explicitly transfers the full
Debian FFmpeg source findings as a conservative reference (no exclusions).
This is not a claim that every reported CVE is reachable.
Both full Trivy and pip-audit scans remain strict, all severities.
No scanner result is assumed safe if a tool fails.

Native GitHub-hosted amd64/arm64 each compare both variants on one runner.
Microbenchmarks use equal 2 CPU / 768 MiB limits and synthetic offline
fixtures. Seven post-warmup samples: Python import startup, SQLite WAL
transactions, WebP conversion, WebM-to-GIF, voice transcode. Record elapsed
and CPU time, process peak RSS and cgroup peak where available. Image size
is Docker's local uncompressed size; not registry transfer size. This is
not an end-to-end live account or production load test.

Acceptance: identical expected behavior and zero test failure, no hidden
findings, verified FFmpeg source/metadata and native runtime permissions,
both architecture reports with image IDs and inventories. Compare image
size and medians within each architecture; do not compare raw timing
between different architectures. Do not select Alpine for release simply
because the base (before application dependencies) has fewer CVEs.
