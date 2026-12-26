#!/usr/bin/env bash
# Native experiment only; never logs in to a registry or pushes images.
set -Eeuo pipefail
variant=${1:?debian or alpine}
out=${2:?evidence directory}
mkdir -p "$out"
case "$variant" in
  debian) dockerfile=Dockerfile; args=(--build-arg "PYTHON_BASE=$DEBIAN_BASE"); base=$DEBIAN_BASE ;;
  alpine) dockerfile=Dockerfile.alpine; args=(--build-arg "ALPINE_BASE=$ALPINE_BASE" --build-arg "DEBIAN_BASE=$DEBIAN_BASE"); base=$ALPINE_BASE ;;
  *) exit 2 ;;
esac
image="max2tg-sec-compare:$variant"
printf '%s\n' "$base" > "$out/base-image.txt"
uname -m > "$out/runner-architecture.txt"
lscpu > "$out/runner-cpu.txt"
test_rc=0
docker build --progress=plain -f "$dockerfile" "${args[@]}" --target test . 2>&1 | tee "$out/test.log" || test_rc=$?
printf '%s\n' "$test_rc" > "$out/test.exit"
build_rc=0
docker build --progress=plain -f "$dockerfile" "${args[@]}" --target runtime -t "$image" . 2>&1 | tee "$out/build.log" || build_rc=$?
printf '%s\n' "$build_rc" > "$out/build.exit"
(( build_rc == 0 )) || exit "$build_rc"
id="$(docker image inspect --format '{{.Id}}' "$image")"
docker image inspect "$id" > "$out/image-inspect.json"
printf '%s\n' "$id" > "$out/image-id.txt"
run=(docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges "$id")
"${run[@]}" python -c "from importlib.util import find_spec; assert find_spec('pip') is None and find_spec('ensurepip') is None; import pymax, pydantic_core._pydantic_core; from app.pymax_client import PyMaxClient"
"${run[@]}" python -c 'import os,pathlib,sqlite3; assert os.getuid()==10001; pathlib.Path("/app/logs/check").write_text("ok"); db=sqlite3.connect("/app/state/check.sqlite"); db.execute("create table probe (id integer)"); db.commit(); db.close()'
state="$(mktemp -d)"
trap 'sudo rm -rf -- "$state"' EXIT
sudo install -d -m 0700 -o 10001 -g 10001 "$state/state" "$state/logs"
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$state/state,dst=/app/state" --mount "type=bind,src=$state/logs,dst=/app/logs" "$id" \
  python -c 'import os,pathlib,sqlite3; assert os.getuid()==10001; pathlib.Path("/app/logs/check").write_text("ok"); db=sqlite3.connect("/app/state/check.sqlite"); db.execute("create table test (id integer)"); db.commit(); db.close()'
"${run[@]}" python -c 'from importlib.metadata import distributions; print("\n".join(sorted(d.metadata["Name"]+"=="+d.version for d in distributions())))' > "$out/resolved.txt"
test -s "$out/resolved.txt"
if grep -Eiq '^pip==' "$out/resolved.txt"; then exit 1; fi
if [[ $variant == alpine ]]; then
  "${run[@]}" apk info -v > "$out/os-packages.txt"
  "${run[@]}" apk info -a max2tg-ffmpeg-minimal > "$out/ffmpeg-package.txt"
  if [[ ${SEC_OCI:-0} == 1 ]]; then
    "${run[@]}" apk info -a opus > "$out/opus-package.txt"
    "${run[@]}" cat /usr/share/licenses/opus/COPYING > "$out/opus-license.txt"
    cmp security/licenses/opus-1.6.1-COPYING.txt "$out/opus-license.txt"
  fi
  if grep -E '^(libxml2|tiff|libtiff|mbedtls|libvpx)(-|$)' "$out/os-packages.txt"; then exit 1; fi
else
  "${run[@]}" dpkg-query -W > "$out/os-packages.txt"
  "${run[@]}" dpkg-query -s max2tg-ffmpeg-minimal > "$out/ffmpeg-package.txt"
  if grep -E '^lib(mbedcrypto16|xml2|tiff6)(:|[[:space:]])' "$out/os-packages.txt"; then exit 1; fi
fi
"${run[@]}" ffmpeg -version > "$out/ffmpeg.txt"
"${run[@]}" ffmpeg -protocols > "$out/ffmpeg-protocols.txt"
for capability in decoders encoders filters demuxers muxers; do
  "${run[@]}" ffmpeg "-$capability" > "$out/ffmpeg-$capability.txt"
done
"${run[@]}" ffmpeg -L > "$out/runtime-license.txt" 2>&1
grep -qi 'Lesser General Public License' "$out/runtime-license.txt"
if grep -Eq -- '--enable-(gpl|nonfree)' "$out/ffmpeg.txt"; then exit 1; fi
"${run[@]}" sh -ec 'ldd "$(command -v ffmpeg)"' > "$out/ffmpeg-linked.txt"
docker build -f "$dockerfile" "${args[@]}" --target ffmpeg-source --output "type=local,dest=$out/ffmpeg-source" .
cp "$dockerfile" "$out/ffmpeg-source/Dockerfile"
(cd "$out/ffmpeg-source" && sha256sum -c SHA256SUMS && sha256sum Dockerfile >> SHA256SUMS)
bench_rc=0
docker run --rm -i --network none --cpus 2 --memory 768m --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$(pwd)/tests/fixtures,dst=/fixtures,readonly" \
  "$id" python - < scripts/sec-benchmark.py > "$out/benchmark.json" || bench_rc=$?
printf '%s\n' "$bench_rc" > "$out/benchmark.exit"
# Do not terminate early on findings; preserve both complete scanner reports.
python_rc=0
"$RUNNER_TEMP/audit-venv/bin/pip-audit" --strict --no-deps --disable-pip --progress-spinner off -r "$out/resolved.txt" -f json -o "$out/python.json" || python_rc=$?
printf '%s\n' "$python_rc" > "$out/python.exit"
scan=(--image-src docker "$image")
if [[ $variant == alpine && ${SEC_OCI:-0} == 1 ]]; then
  archive="$(mktemp "$RUNNER_TEMP/sec-docker-save-XXXXXX.tar")"
  docker save -o "$archive" "$id"
  python3 scripts/sec-oci-export.py "$archive" "$out/oci" "$id"
  rm -f "$archive"
  # Bind compiled-source evidence to the actual installed executable.
  "${run[@]}" sh -ec 'sha256sum /usr/bin/ffmpeg | cut -d " " -f 1' > "$out/runtime-ffmpeg.sha256"
  cmp "$out/ffmpeg-source/ffmpeg-binary.sha256" "$out/runtime-ffmpeg.sha256"
  # Exercise the Pillow backport on this exact runtime ID, not only the test stage.
  docker run --rm -i --network none --cap-drop ALL --security-opt no-new-privileges "$id" \
    python - < scripts/sec-runtime-pillow.py > "$out/runtime-pillow.txt"
  python3 scripts/sec-oci-verify.py "$out/oci" "$id" > "$out/oci-identity.json"
  digest="$(jq -er .manifest_digest "$out/oci-identity.json")"
  scan=(--input "$out/oci@$digest")
fi
trivy_rc=0
"$RUNNER_TEMP/trivy" image --scanners vuln --pkg-types os,library --exit-code 1 --exit-on-eol 1 --timeout 10m --format json --output "$out/image-vuln.json" "${scan[@]}" || trivy_rc=$?
printf '%s\n' "$trivy_rc" > "$out/trivy.exit"
"$RUNNER_TEMP/trivy" image --format cyclonedx --output "$out/sbom.cdx.json" "${scan[@]}"
jq -e 'any(.components[]; .name == "max2tg-ffmpeg-minimal")' "$out/sbom.cdx.json"
if [[ $variant == alpine && ${SEC_OCI:-0} == 1 ]]; then
  python3 scripts/sec-oci-verify.py "$out/oci" "$id" > "$out/oci-identity-after.json"
  cmp "$out/oci-identity.json" "$out/oci-identity-after.json"
  jq -e --arg id "$id" '.Metadata.ImageID == $id' "$out/image-vuln.json"
  printf '%s\n' "${GITHUB_SHA:?}" > "$out/source-commit.txt"
  (cd "$out" && sha256sum oci-identity.json oci-identity-after.json image-vuln.json sbom.cdx.json python.json resolved.txt image-id.txt source-commit.txt ffmpeg-source/SHA256SUMS runtime-ffmpeg.sha256 runtime-pillow.txt runtime-license.txt opus-license.txt opus-package.txt ffmpeg-package.txt benchmark.json test.exit build.exit benchmark.exit python.exit trivy.exit > scan-evidence.sha256)
fi
test "$(docker image inspect --format '{{.Id}}' "$image")" = "$id"
jq -e '(.Results | type) == "array"' "$out/image-vuln.json"
jq -r '.Results[]? | .Target as $target | .Vulnerabilities[]? | [$target,.PkgName,.InstalledVersion,.VulnerabilityID,.Severity,(.FixedVersion // "")] | @tsv' "$out/image-vuln.json" > "$out/findings.tsv"
jq -e 'all(.dependencies[]; (.skip_reason | not) and ((.vulns // []) | length == 0))' "$out/python.json" || python_rc=1
printf 'test=%s build=%s benchmark=%s pip-audit=%s trivy=%s\n' "$test_rc" "$build_rc" "$bench_rc" "$python_rc" "$trivy_rc"
(( test_rc == 0 && build_rc == 0 && bench_rc == 0 && python_rc == 0 && trivy_rc == 0 ))
