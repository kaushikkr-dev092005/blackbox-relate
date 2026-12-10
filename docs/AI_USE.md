# How AI was used

## Building this repository

All of the code, tests, documentation and the viewer in this repository were written by an **AI coding agent: Kiro, running a Claude model**, working through a shell, file editing and web fetching, from a written brief and a sequence of short approvals from the author (see [`PROMPTS.md`](PROMPTS.md)). The human author set the goal, chose the constraints, approved each milestone and each decision that was a real choice (creating the public repository, pinning the MCP SDK, no bundler and vendoring, skipping an LLM mode, rewording the synthetic incident), and reviewed the results the agent reported. The agent made the implementation decisions inside those bounds.

What the agent did, concretely:

- ran the spikes (installing Relate, trying `.rl` and OPFS loading in a real browser, testing the vector and path syntax) and wrote down what actually happened, including the things that did not work: raw `.rl` files cannot be loaded in the browser; the newest `mcp` major version was avoided; `coverage 7.18` needs Python 3.11, which the continuous-integration run discovered after the project had claimed 3.10;
- wrote the gateway, guard, seeder, queries, export, verification, viewer and tests, and ran them;
- found and fixed its own bugs. Some are recorded in [`SPIKES.md`](SPIKES.md): a hop count that included an extra relationship, a guard message that described a call in the wrong direction, a fallback that overwrote its own explanation. Others are not: byte-order marks that PowerShell wrote into 14 files (one broke `pip install`, another silently disabled the first line of `.gitignore`) and a log in `PROMPTS.md` corrupted by shell escaping, which was rewritten;
- installed the Relate CLI and ran `relate skill install`, which copied Relate's agent skill into several agent skill directories in the home folder of the machine used for the build. That skill and `relate agent-context` were the syntax source for the Cypher in this project.

A **second mission** added the causal event graph (record and replay engine, blame, hazards, fork and incremental replay, waste, hash chain, the trace viewer) and a redesign of the guard viewer to a visual reference image supplied by the author. The author's instructions for it are quoted in [`PROMPTS.md`](PROMPTS.md). The agent measured every number the README quotes by running the command that prints it, and recorded what did not work: `relate pull` / `push` and the Neo4j Browser UI were not tried, an unbounded path pattern did not finish, the first design of the stale-read rule false-positived on the control run and was tightened, and several hand-computed expectations in the agent's own tests were wrong and were corrected against the data.

A **third mission** replaced the order-only lost-update rule with a three-part verdict, added the four-choice incident view, the claims policy, the instrumented capture, the impact analysis, three evaluations and the portable evidence bundle. The agent reproduced the false CLOBBERED verdict first (a failing test, kept in docs/evidence/), measured every figure it quotes by running the evaluation that prints it, and recorded what did not work: the first HTTPX run returned empty static predictions for 397 of 413 functions because of a resolver gap (both runs are published), the hard attribution cases the content rule gets wrong were kept in the table, and no live model session was run because that spends the owner's credits. Several of its own test expectations were wrong and were corrected against the data.

## Is there AI in the product?

**No.** The software makes no model calls, needs no API key, and contacts no external service. The three "agents" in the demo are deterministic scripted policies (see the README), and the incident-similarity feature uses a hashing embedding, not a model.

## Verification of AI-written work

Claims in the README that could be checked are checked by tests: every Cypher statement shown is the text the tests run (`tests/test_docs.py`), the vendored libraries are re-hashed (`tests/test_viewer_vendor.py`), the recording is re-verified (`python -m blackbox verify`), and the continuous-integration workflow runs the whole flow on Linux, macOS and Windows. Where a measured result was weaker than the brief hoped (the synthetic incident ranking, the lexical embedding), the README reports the measurement.

## Tools used

Kiro (AI coding agent), Claude (model), Relate CLI and its agent skill, Playwright (driving a real Chrome for the viewer tests and for the README screenshots and GIF frames), Pillow (assembling the GIF).
