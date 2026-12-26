# SEC-09–13 — Alpine release candidate

Base: PR #18, 0e126016fd42ab645382e61c8350c12187481580.
Status: NO-GO, until both native builds and all security checks are verified.

- SEC-09: keep all FFmpeg source findings from the live Debian reference;
  supplement with the exact compile object list and component configuration.
  Backport CVE-2026-38350 from upstream commit
  https://github.com/FFmpeg/FFmpeg/commit/aca41d3d9327be4d6ab036f494b700118fcc04e1
  (Debian tracker https://security-tracker.debian.org/tracker/CVE-2026-38350).
  In 7.1.6 the two _1-template interpolation hunks are absent; all five
  applicable upstream hunks were applied with no fuzz against the exact
  Debian source, then regenerated as a version-specific patch with SHA256.
  The source export includes that patch; the conservative reference retains
  the advisory even after native regression. No synthetic version bump.
  Also backport CVE-2026-151033 (hflip; upstream commit
  https://github.com/FFmpeg/FFmpeg/commit/24f8e5dc69c12bb0eb8bcf471ff00fbb0c9ac49d).
  Native evidence revealed hflip is compiled despite explicit minimal filters
  due to CLI dependencies. The exact upstream patch applies with no fuzz.
  A direct libavfilter regression for odd Bayer widths 1 and 3 fails on
  unpatched 7.1.6 and passes after backport locally; run it against the
  exact FFmpeg static libraries in each native APK build.
  Keep the raw source finding and require native verification.
  No object-absence observation is a VEX assertion, scanner exemption or a
  claim of a fix. Unknown/new advisories stay blocking. Reduce the candidate
  input and binary surface: disable test-only lavfi, VP9 encoding, WebM muxer,
  remove libvpx, restrict video mapping, pixels and metadata. Verify real VP8,
  VP9 and Ogg/Opus using synthetic static fixtures.
- SEC-10: Pillow CVE-2026-137940 official source patch and regression stay
  mandatory; upstream still has no released fixed version on 2026-12-25.
  Preserve version-based finding; no replacement version or ignored CVE.
- SEC-11: run Bandit with --ignore-nosec and source Trivy, no exclusions.
  B106 marks an empty protocol field (AUDIO wire representation), not a
  secret. B606 marks deliberate execv with resolved path, fixed arguments
  and no shell: it replaces the limit-enforcing worker, avoiding an orphaned
  second process on timeout. These are explicit findings, not hidden or
  relabelled; do not make cosmetic changes to fool the scanner.
- SEC-12: APK license metadata and runtime ffmpeg -L; pin the Debian source
  archives and include all source archives, configuration, object list,
  APKBUILD, Dockerfile and checksums. LGPL 2.1-or-later; no GPL/nonfree.
  FFmpeg is a separate executable, not linked to the Python bridge, and
  its internal libraries are static; external libopus is dynamically linked.
  Include the exact upstream Opus 1.6.1 COPYING notice in the runtime and
  source evidence; runner checks actual installed version, apk metadata
  and byte-for-byte notice. Upgrade beyond 1.6.1 requires notice review.
  See https://ffmpeg.org/legal.html. Release still requires durable
  corresponding-source access alongside the actual binary, license notices
  (including libopus and other image components), and a redistribution
  review. CI artifacts expire and do not by themselves establish compliance.
- SEC-13: export the exact tested Alpine image locally to OCI (no registry),
  require its config digest to equal the tested image ID, verify every
  descriptor and uncompressed layer digest, scan by OCI manifest digest,
  verify again and bind raw Trivy, SBOM, pip-audit and inventory with SHA256.
  Export from docker save by copying the original config bytes and
  validating each uncompressed layer; Skopeo's Docker-to-OCI conversion
  rewrote the config in a real CI run, correctly rejected by the verifier.
  Retain the OCI layout and findings as CI artifacts. Require source and
  both native jobs; all nonzero/absent results fail closed. No exceptions or
  changes to repository rules, main, GHCR or production. A future publication
  workflow must consume the exact vetted OCI bytes, not rebuild or retag an
  unverified artifact. An actual registry manifest digest is not claimed.

References: https://security-tracker.debian.org/tracker/source-package/ffmpeg,
https://github.com/advisories/GHSA-rr9w-vmjp-9cg9,
https://trivy.dev/docs/latest/target/container_image/.

## 2026-12-26 — evidence checkpoint (run 51807630417)

Exact input HEAD: `99c490b1c4780d860fd406e9bbe856b55a41d2b8`.
[Native CI run](https://github.com/indie-master/MAX2TG-Bridge/actions/runs/51807630417).
All three downloaded ZIP SHA256 digests match the GitHub artifact metadata.
Both native Alpine builds, 904 tests + 5 subtests per architecture and the
runtime benchmark passed; the strict scanner/gate jobs failed. Independently
reverified both complete OCI layouts, all descriptor bytes and layer diff IDs,
and the archived source/evidence checksums locally.

| Architecture | Verified local OCI manifest SHA256 |
| --- | --- |
| amd64 | c6197d03e7a56c278620bbc4b5a2e89b4a50b0e881cdf2a25c8c7583c8e49550 |
| arm64 | fed8d05559d5eb24e5c300d7428db7bfa3fa706346e9cd567e8c09c5614a4513 |

Each architecture retained all 78 source findings. The updated triage script
was replayed against both archived evidence sets:

- 71 mapped objects not built (mapping review still required, not VEX).
- 3 affected components disabled: CVE-2026-125224 (Vorbis parser and decoder;
  callback is conditional in 7.1.6; compare upstream [fix](https://github.com/FFmpeg/FFmpeg/commit/90f5e61a1da2dcc0050169af8ca593530f26071b)),
  CVE-2026-125263 (liblcevc), CVE-2026-156395 (Vulkan/scale_vulkan).
- CVE-2026-151033: exact backport hash and native odd-width regression PASS.
- CVE-2026-38350: exact backport present; targeted direct regression remains
  outstanding.
- CVE-2026-137076 and CVE-2026-150646: process isolation/fixed scaling
  arguments mitigate the cited scenarios in the bridge; underlying source
  is not proven fixed. No waiver.

Pillow CVE-2026-137940 is the only raw Alpine Trivy finding on each
architecture; pip-audit likewise fails. The pinned source patch and existing
test-stage regressions pass, but upstream [latest release](https://github.com/python-pillow/Pillow/releases/latest)
is still 13.0.0 as verified on 2026-12-26. No fictitious version or exclusion.
The next run tests the division/modulo regression on the exact runtime ID
and binds it and the compiled/installed FFmpeg executable SHA256 to the
scan evidence.

Bandit reported B106 (empty AUDIO wire token) and B606 (worker execv).
The native AUDIO payload now has an immutable empty-only field contract,
with tests for serialization and rejection of video credentials. The
decoder worker now uses inherited pipes and limits, an isolated process
group and group cancellation to avoid a surviving FFmpeg subprocess.
Local manual VP8/VP9 conversion and a real cancellation test with a
synthetic sleeping child passed; the new native CI must verify the changes.

The previous CI confirmed the LGPL runtime banner and the Opus 1.6.1
BSD-3-Clause notice and package version on both architectures. Durable
corresponding-source distribution and complete redistribution review remain
release prerequisites. No registry publication or production change.

**Decision: NO-GO.** No scanner suppression; raw source and runtime findings
remain blocking. The new commit requires its own CI evidence, not the
historical digests above.
