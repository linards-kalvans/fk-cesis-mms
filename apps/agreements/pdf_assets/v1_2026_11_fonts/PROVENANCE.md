# Bundled fonts for production agreement template `v1-2026-11`

These three faces are vendored **byte-for-byte** so the operative agreement PDF
does not depend on the fonts installed on the host or in the runtime image
(`fonts-dejavu-core` may ship different bytes or be absent).

| File | SHA-256 (pinned in `PRODUCTION_ASSET_DIGESTS`) |
| --- | --- |
| `DejaVuSans.ttf` | `ae7b7855e115a5966d8b1b3f80f254ccc117ec86f9965e202ee2940453837280` |
| `DejaVuSans-Bold.ttf` | `5c1247acef7f2b8522a31742c76d6adcb5569bacc0be7ceaa4dc39dd252ce895` |
| `DejaVuSansMono-Bold.ttf` | `3a3c502eeff669a231549e80df9f7c49de109bafe303170409e905d0b31a38fe` |

## Source

* Debian packages: `fonts-dejavu-core` (Sans and Sans Bold) and
  `fonts-dejavu-mono` (Sans Mono Bold)
* Package version: `2.37-8`
* Upstream project: DejaVu fonts — https://dejavu-fonts.github.io/
* Installed path used for the copy: `/usr/share/fonts/truetype/dejavu/`
* Debian package copyright/provenance: `/usr/share/doc/fonts-dejavu-core/copyright`
  and `/usr/share/doc/fonts-dejavu-mono/copyright`

## License

Upstream DejaVu license (Bitstream Vera derivative) — see `LICENSE-DejaVu.txt`
in this directory. The same notice accompanies the Debian package.

## Refresh procedure

Keep these files unchanged. A **new** template version must have its own
asset directory, digests, and provenance. Any drift in this version fails
closed with `asset_digest_mismatch`.
