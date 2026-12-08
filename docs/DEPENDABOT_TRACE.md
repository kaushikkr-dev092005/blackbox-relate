# Did the second Dependabot update preserve the first?

Two consecutive commits in GitHub's `actions/checkout` repository changed the same workflow. Both commits name `dependabot[bot]` as author. The first upgraded Docker's build action. The next upgraded its login action. **The build upgrade survived the second edit.** The commit history establishes that result even though it cannot establish the bot's read version. [First commit](https://github.com/actions/checkout/commit/e8cb398be4a550817e382abf69e4c12c76fce1f2) · [Second commit](https://github.com/actions/checkout/commit/b9e0990d219a03df7633c93f6f005a8fecbcab22)

| File version | docker/build-push-action | docker/login-action |
|---|---|---|
| 0, before either update | v6.5.0 | v3.3.0 |
| 1, after the build update | v7.2.0 | v3.3.0 |
| 2, after the login update | v7.2.0 | v4.2.0 |

### Inspect it offline

From the Blackbox repository root after installation, import the [captured snapshots](../examples/dependabot-checkout.json). Query the reopened store for the exact dependency line in each version.

```sh
python -m blackbox record --events examples/dependabot-checkout.json --store runs/dependabot.rl
python -m blackbox query "MATCH (v:FileVersion {run: 'dependabot-checkout'}) RETURN v.version_no AS version, v.content CONTAINS 'uses: docker/build-push-action@v7.2.0' AS has_build_upgrade ORDER BY version" --store runs/dependabot.rl
python -m blackbox edit-bases dependabot-checkout --store runs/dependabot.rl
```

The query returns false, true, true. Both edit-base findings are **insufficient evidence**. Git records parent commits, authors and file contents. A bot can prepare a change before it is rebased or merged. To answer whether it used a stale read, instrument the tool that opened the file and carry that read's reference and version into the write. The [event format](EDIT_TRACE.md) documents those fields.

### Reproduce the capture from the independent source

```sh
git init runs/checkout-source
git -C runs/checkout-source fetch --depth=3 https://github.com/actions/checkout.git b9e0990d219a03df7633c93f6f005a8fecbcab22
python examples/capture_git_updates.py runs/checkout-source .github/workflows/update-test-ubuntu-git.yml e8cb398be4a550817e382abf69e4c12c76fce1f2 b9e0990d219a03df7633c93f6f005a8fecbcab22 --out runs/recaptured.json
git diff --no-index -- examples/dependabot-checkout.json runs/recaptured.json
```

An empty diff and exit code 0 confirm the capture matches. To adapt this to your own repository, supply a local checkout, one existing UTF-8 file path and consecutive full commit IDs in oldest-first order. The adapter reads Git objects directly, including the initial parent's blob. Each write records its author, commit, parent and resulting blob ID. It rejects gaps, merges and commits without a content change to the selected file. This is a trace of committed file states. Uncommitted edits and internal tool calls are outside its scope. Upstream workflow text is distributed under the [original MIT license](../examples/dependabot-checkout.LICENSE).
