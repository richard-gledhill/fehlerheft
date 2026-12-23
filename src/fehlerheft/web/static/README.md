# Vendored static files

Everything here is shipped with the app so nothing is loaded from the network at runtime (NFR2).

## htmx

`htmx.min.js` is [htmx](https://htmx.org/) 2.0.11, copied unmodified from `dist/htmx.min.js` in the official npm
package.

| | |
| --- | --- |
| Version | 2.0.11 |
| Source | https://registry.npmjs.org/htmx.org/-/htmx.org-2.0.11.tgz (npm package `htmx.org`, built from https://github.com/bigskysoftware/htmx) |
| Tarball SHA-1 (as published by the registry) | `a85363c4c5af94cd634df04c4b83d06dd0e91aa7` |
| `htmx.min.js` SHA-256 | `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717` |
| Licence | Zero-Clause BSD (0BSD) |

To upgrade, download the new package from the same registry, replace the file, and update this table.

## Fonts

`fonts/` holds the latin variable-weight `woff2` files of Inter (text) and Space Grotesk (headings), each copied
unmodified from `files/` in the official [Fontsource](https://fontsource.org/) npm package, with its licence text
(SIL Open Font License 1.1) copied from the package's `LICENSE`.

| | Inter | Space Grotesk |
| --- | --- | --- |
| Version | 5.3.2 | 5.3.1 |
| Source | https://registry.npmjs.org/@fontsource-variable/inter/-/inter-5.3.2.tgz | https://registry.npmjs.org/@fontsource-variable/space-grotesk/-/space-grotesk-5.3.1.tgz |
| Tarball SHA-1 (as published by the registry) | `645bd03c4122c3aec900498e842283d3bd9c45de` | `cb5214cc15b0a015aeef5790aa6d1cd46ddd470e` |
| Licence | SIL OFL 1.1 | SIL OFL 1.1 |

| File | SHA-256 |
| --- | --- |
| `fonts/inter-latin-wght-normal.woff2` | `7607354f1c7c3affaa83d5efbc70b35528d5f4a9d2976f5537c21a5ffc9caa90` |
| `fonts/inter-LICENSE` | `3b0a5fca3d17942cde889069889dedbbbd075e9b599968c82a95f4d944e9b345` |
| `fonts/space-grotesk-latin-wght-normal.woff2` | `0640890476fc1198ab4de571fb658de443c4d85b66466ec09534a8737ab1ce9d` |
| `fonts/space-grotesk-LICENSE` | `18a4de52385f6b988782639d5d0cc1326e5a8c2de9a7f01d7b20d9aedcc60943` |

## Licence notice (htmx)

Zero-Clause BSD

Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee is hereby
granted.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS SOFTWARE INCLUDING ALL
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN
AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
