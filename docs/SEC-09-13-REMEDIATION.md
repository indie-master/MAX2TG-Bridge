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
