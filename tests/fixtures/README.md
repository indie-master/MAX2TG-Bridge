Synthetic, generated test assets; no real user content. The VP8 and VP9 streams
contain FFmpeg testsrc2 shapes, and the Ogg stream contains a single synthetic
test signal. Base64 preserves binary fixtures in a text-only repository.
Decode with base64 -d; use the same fixtures in regression and benchmark.
These fixtures replace test-only FFmpeg encoders, muxers and lavfi generators
previously shipped in the runtime image. The candidate must decode both VP8 and
VP9 and re-encode Opus without a VP9 encoder or a WebM muxer.
