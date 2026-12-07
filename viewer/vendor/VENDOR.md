# Vendored third-party code

The viewer has no bundler, no CDN and no runtime npm dependency. The two libraries below are committed
here, unmodified, so a fresh clone served with `python -m http.server` works offline.

| Library | Version | License | Upstream |
|---|---|---|---|
| `@relate/relate-wasm` (Relate compiled to WebAssembly) | 1.5.0 | Apache-2.0 | https://www.npmjs.com/package/@relate/relate-wasm, source https://github.com/relatedb/relate |
| Cytoscape.js | 3.35.0 | MIT | https://www.npmjs.com/package/cytoscape, source https://github.com/cytoscape/cytoscape.js |
| Inter (variable, latin subset, woff2) | v20 | SIL OFL 1.1 | https://github.com/rsms/inter |
| JetBrains Mono (variable, latin subset, woff2) | v24 | SIL OFL 1.1 | https://github.com/JetBrains/JetBrainsMono |

Sources of the copies (checked against the npm registry on 7 Dec 2026):

- Relate: https://registry.npmjs.org/@relate/relate-wasm/-/relate-wasm-1.5.0.tgz
  (tarball SHA-256 `e9a50713fa006a5d57601151a59697db828d24205d77616e84e39f7e981a6b98`,
  npm integrity `sha512-SmGrJMqaRWU8dPgGdPkHeb1i8o9HPo7YZOijlxNFvnR5jB82bOdzyml43yOqsGZCeCcUPP3VCri8uZ/STrvD4g==`)
- Cytoscape: https://registry.npmjs.org/cytoscape/-/cytoscape-3.35.0.tgz
  (tarball SHA-256 `058a81a7534777ea68dc737e9b77bd5b701e00acd9bee246245a576eeeac32e6`,
  npm integrity `sha512-sMvBIXiGMnhkCaWz2R06FwF/27MNlS+Tqvi17foO9UhnUg3XGZccKjxsvEqQFAQYMSSZmN5SxYzUYlQ0DOJJ3g==`)

## Fonts

The two woff2 files in onts/ are the latin subsets that Google Fonts serves for Inter and JetBrains Mono. They were taken byte-for-byte from the design export the viewer's look is based on, not downloaded by this repository, so their exact upstream file is not independently verified here; the licence text of both families is in onts/OFL.txt. The viewer references them with relative URLs only.

## What was copied, and the one rename

Relate files are byte-identical to the package: `relate.js`, `relate_bg.wasm`, `trap.js`, `opfs.js`,
`snippets/` (the OPFS helper that `relate.js` imports by relative path), plus the package's `package.json`
and `README.md`. The `.d.ts` files are not needed at runtime and were left out.
`LICENSE-APACHE-2.0.txt` is the Apache License 2.0 text from https://www.apache.org/licenses/LICENSE-2.0.txt
(the package ships no license file of its own).

Cytoscape's native ESM build `dist/cytoscape.esm.min.mjs` is stored as `cytoscape.esm.min.js`. The bytes are
identical; only the extension changed, because some operating systems map `.mjs` to a MIME type that browsers
refuse for module scripts, while `.js` is served as JavaScript everywhere.

## SHA-256 of every vendored file

`tests/test_viewer_vendor.py` recomputes these and fails if any file differs or an unlisted file appears.

```
eb319c6e6f233607f71e8e2f450391751883cfc0eeb3ca7ef574c13d1d9c2203  cytoscape/LICENSE
aa33b0103bbdb721aeb1506000cb6e056692400baba7264c552d000b09da01f2  cytoscape/cytoscape.esm.min.js
5c73052500c07aa7f66d945be8d599057157055c20919258a39fb1d8de376ae0  cytoscape/package.json
e5c9d7d7d70b06fb932f988c5f58329a436e1568d5456b148ba6c4cdfe3a770c  fonts/OFL.txt
acc60d454f46f2ba233c516aa3299aa60e1f49ffd0f06b8392a7c772a5694087  fonts/inter-latin.woff2
83c005d49d8a6a50474c73a5a36ac0468076e9c4a29da7bdb14995d80560a5be  fonts/jetbrains-mono-latin.woff2
cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30  relate-wasm/LICENSE-APACHE-2.0.txt
9eab2dd4db36efcb88b78b15ce5dfd78aae3da8c5f74319214e84b5e314de74a  relate-wasm/README.md
493a1c8d8a761ead191addd9701a2dd15276db250cda2323ad3659c1c9c7474e  relate-wasm/opfs.js
dace53432bc6b8a8241fb8c21db35d87455390f8b0779214383fca103b3b13bc  relate-wasm/package.json
b7fda705dfb5399ba55d49e9c37ab1f67831c14f284eab0d682dfa22c6b66d14  relate-wasm/relate.js
2d09fe9dc67edec690f84bd8feb097b25ffeb94eb9fd92074f7df4e7a551e5ac  relate-wasm/relate_bg.wasm
493a1c8d8a761ead191addd9701a2dd15276db250cda2323ad3659c1c9c7474e  relate-wasm/snippets/relate-wasm-a53e75858bb6d8c3/js/opfs.js
b2f6ff97766abf4c40de821569d7c6bb3397d15ce63b371744d1ba67f76b9e45  relate-wasm/trap.js
```

(`relate-wasm/opfs.js` and the copy under `snippets/` are the same file.)

## Updating

Download the new tarball, copy the same files, recompute the hashes with `python scripts/vendor_hashes.py`, and
update this file. Nothing else in the viewer references a version.

## Not modified

The Relate logo and mascot are not used anywhere in this repository.
