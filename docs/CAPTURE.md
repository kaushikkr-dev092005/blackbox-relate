# Capture a real session through the instrumented tool

A transcript says an agent edited a file. It does not say which bytes the agent had read. A Git parent or a timestamp cannot say it either: two agents
on one working tree can branch from the same commit and still have read different versions. So the read itself is instrumented.

| Tool call | What is recorded | Label |
|---|---|---|
| `read_file(session, path)` | the version number and SHA-256 the read returned, returned to the agent as a **token** `path@v3:ab12cd34ef56` | recorded |
| `edit_file(session, path, content, base_token)` | the token the agent cites as its base | declared |
| | the head version immediately before the write, the resulting version and hash, the bytes written | recorded |
| | the agent's stated intent | declared |
| `run_tests(session, argv)` | per test id outcomes (from a JUnit file), the tree digest, the Git revision | recorded |
| anything that changes a file without this tool | a version with writer `unknown`, noticed at the next read or edit | recorded (attribution lost, and says so) |

A fourth label, `heuristic`, is for candidates found by matching lines; it is never used as the base of an edit. A fifth, `rerun`, marks results of
replaying captured tool actions. A failed write is logged with `ok: false` and changes nothing.

The same tools are served by the gateway (`read_file`, `edit_file` over MCP), where `edit_file` also refuses a path another session holds a live claim on.
The standalone class is `blackbox.capture.CaptureWorkspace`.

## Why each supported tool needs this

| Tool (installed here) | Native evidence | Why the instrumented tool is needed |
|---|---|---|
| Kiro CLI 3.10.0 | session transcripts, MCP | transcripts carry no observed byte versions; an MCP server (`python -m blackbox serve --stdio`) can supply them |
| Claude Code 2.1.332 | hooks, transcripts, MCP | same; a `PostToolUse` hook sees the call but not the bytes the model had in context |
| Codex CLI 0.172.0 | transcripts, MCP | same |

## What exists, and what does not

- **Implemented and tested:** the tools, the log format (`blackbox-capture/1`), import to `blackbox-edits/1`, idempotent import (the same log twice adds nothing; a different log
  under the same run id is refused; an interrupted import leaves no half-written run), sanitising (secrets, e-mail addresses, home paths, unrelated files; hashes and tokens are
  recomputed so the bundle stays self-consistent), bundles with a one-command reconstruction, bypass detection, and a comparison of what Git/JUnit alone can support.
- **A labelled fixture:** `examples/capture/fixture-bundle` was produced by `examples/capture/make_fixture.py`: two scripted sessions with four coordination barriers on a tiny MIT
  project, no model. Its manifest says `kind: scripted-fixture`. It exercises every case (a lost update, a preserved change, a bypass, a missing base, a failed write).
- **Real sessions now exist:** five sealed bundles, each with two real Claude Code sessions per condition, recorded through this gateway and sealed under `evals/milestone/` (protocol, commands and
  verdicts in [MILESTONE.md](MILESTONE.md)). They are separate from the scripted fixture above, which stays labelled as a fixture. The attribution group "real captures" has 21 writes.

## Recording a real pair of sessions (the owner's step)

1. `python -m blackbox serve --stdio --store runs/live --target <small licensed checkout>`; register it as an MCP server in the tool, and tell the agents to use `read_file` and `edit_file`.
2. Give both sessions their prompts; keep the barrier (second session starts after the first has read). Disclose the tool and version, the prompts and the scheduling.
3. `python -c "from blackbox import capture_bundle; ..."` or adapt `examples/capture/make_fixture.py`: `capture_bundle.build(raw_log, out, meta={kind: "real-session", ...}, keep_paths=..., home_hints=[<your user name>])`.
4. Anyone can then run `python -m blackbox capture reconstruct <bundle> --store out.rl` with no model and no key.

## Reconstruct the fixture

```text
python -m blackbox capture reconstruct examples/capture/fixture-bundle --store runs/capture.rl
```

prints each edit's read freshness, effect, end state and verdict, and exits 3 because the fixture contains a planted lost update.

## What Git and JUnit alone can support

| Conclusion | Git + JUnit only | Instrumented capture |
|---|---|---|
| which bytes an agent had seen when it edited | no | yes |
| which agent wrote each version | the committer only | yes |
| whether a later write kept or removed an earlier change | yes | yes |
| state at the end | yes | yes |
| attribution of edits made outside the tool | n/a | no (marked `unknown`) |

`tests/test_capture.py::test_git_and_junit_alone_cannot_say_what_was_read_but_the_instrumented_capture_can` pins the first row: the same history imported from Git has every edit `unassessable`.
