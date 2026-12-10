"""MCP front end of the gateway: streamable HTTP with a bearer token, or stdio for one external agent."""
from __future__ import annotations

import asyncio
import hmac
import secrets
import socket
import sys
import threading
import time
from typing import Any

import anyio
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError as McpToolError

from blackbox.gateway import Gateway, ToolError

INSTRUCTIONS = (
    "Blackbox gateway: the single writer of a Relate graph recording a multi-agent coding run. "
    "Read with read_cypher (read-only, 100 rows max), blast_radius and similar_incidents. "
    "Write with record_inspection, record_test_run, hypothesize, lock_invariant and propose_edit; "
    "every write gets the next global seq. propose_edit is checked by a graph-backed guard "
    "(STALE_BASE, INVARIANT_BREACH, CLAIM_HELD). Pass the head_seq you last read as base_seq. "
    "Before editing a file, call check_edit (and claim_files for the files you will change)."
)


def build_mcp(gw: Gateway, host: str = "127.0.0.1", port: int = 8000, tools: set[str] | None = None) -> FastMCP:
    """`tools` limits which gateway tools are exposed to the agent (default: all). An experiment uses it to give two conditions different tool sets."""
    mcp = FastMCP("blackbox-gateway", instructions=INSTRUCTIONS, host=host, port=port, log_level="WARNING")
    if tools is not None:
        register = mcp.tool

        def only_listed(*a, **kw):
            decorate = register(*a, **kw)
            return lambda fn: decorate(fn) if fn.__name__ in tools else fn
        mcp.tool = only_listed

    async def run(fn, *args, **kwargs) -> Any:
        try:
            return await anyio.to_thread.run_sync(lambda: fn(*args, **kwargs))
        except ToolError as exc:
            raise McpToolError(str(exc)) from exc

    @mcp.tool()
    async def get_schema() -> dict:
        """Labels, relationship types, counts and a description of the graph schema."""
        return await run(gw.get_schema)

    @mcp.tool()
    async def read_cypher(statement: str, parameters: dict | None = None) -> dict:
        """Run a read-only Cypher statement (Relate, Cypher 25). At most 100 rows; `truncated` says if more exist."""
        return await run(gw.read_cypher, statement, parameters)

    @mcp.tool()
    async def blast_radius(symbol_id: str, hops: int = 3) -> dict:
        """Symbols within `hops` CALLS hops of a symbol (either direction), with covering tests and active invariants."""
        return await run(gw.blast_radius, symbol_id, hops)

    @mcp.tool()
    async def similar_incidents(text: str, k: int = 3) -> dict:
        """Top-k historical incidents (synthetic seed data) most similar to some text, by vector similarity."""
        return await run(gw.similar_incidents, text, k)

    @mcp.tool()
    async def get_source(symbol_id: str) -> dict:
        """Current source of a symbol in the working tree, with the head_seq to use as base_seq."""
        return await run(gw.get_source, symbol_id)

    @mcp.tool()
    async def record_inspection(agent: str, symbol_ids: list[str], note: str = "") -> dict:
        """Record that an agent inspected symbols."""
        return await run(gw.record_inspection, agent, symbol_ids, note)

    @mcp.tool()
    async def record_test_run(agent: str, scope: str = "all") -> dict:
        """Run pytest on the working tree (scope 'all' or a tests/ path or node id) and record the result and failures."""
        return await run(gw.record_test_run, agent, scope)

    @mcp.tool()
    async def hypothesize(agent: str, text: str, confidence: float, explains_failure_ids: list[str]) -> dict:
        """Record a root-cause hypothesis (confidence 0..1) explaining TestFailure ids."""
        return await run(gw.hypothesize, agent, text, confidence, explains_failure_ids)

    @mcp.tool()
    async def lock_invariant(agent: str, symbol_id: str, statement: str, test_nodeid: str) -> dict:
        """Lock an invariant: a currently passing test that must stay green, protecting a symbol, with a reason."""
        return await run(gw.lock_invariant, agent, symbol_id, statement, test_nodeid)

    @mcp.tool()
    async def propose_edit(agent: str, symbol_id: str, new_source: str, rationale: str, base_seq: int) -> dict:
        """Propose replacing a symbol's source. The guard checks STALE_BASE and INVARIANT_BREACH before applying."""
        return await run(gw.propose_edit, agent, symbol_id, new_source, rationale, base_seq)

    @mcp.tool()
    async def impact(query: str, max_hops: int = 6, text: bool = False, pick: int | None = None) -> dict:
        """Read-only impact of changing a Python symbol or file: transitive callers with hop counts and paths, public APIs reached, ranked tests with reasons, history-only co-change, coverage gaps and unresolved calls. Query by symbol (ledger.money.round_money) or path; text=true resolves wording to candidate symbols."""
        return await run(gw.impact_query, query, max_hops, text, pick)

    @mcp.tool()
    async def read_file(session: str, path: str) -> dict:
        """Read a file and get its version token. Cite that token as base_token in edit_file: it is how the base of your edit is verified."""
        return await run(gw.read_file, session, path)

    @mcp.tool()
    async def edit_file(session: str, path: str, content: str, base_token: str | None = None, intent: str = "") -> dict:
        """Replace a whole file. base_token is the token read_file gave you. Refused if another session holds a live claim on the path."""
        return await run(gw.edit_file, session, path, content, base_token, intent)

    @mcp.tool()
    async def check_edit(session: str, path: str) -> dict:
        """Ask BEFORE editing a file: allow, advise, hold or insufficient (policy claims-policy/1). Returns the conflicting session, the path of up to two hops with its evidence, likely affected tests and the next action. Changes no file."""
        return await run(gw.check_edit, session, path)

    @mcp.tool()
    async def claim_files(session: str, paths: list[str], request_id: str | None = None, ttl_seconds: float = 300.0) -> dict:
        """Claim files exclusively for a session (all or nothing, leased, idempotent per request_id). Keep the tokens: release and renew need them."""
        return await run(gw.claim_files, session, paths, request_id, ttl_seconds)

    @mcp.tool()
    async def release_claim(session: str, path: str, token: str, reason: str = "released") -> dict:
        """Release a claim (reason: released, verified or handoff). A stale token never clears a newer claim."""
        return await run(gw.release_claim, session, path, token, reason)

    @mcp.tool()
    async def renew_claim(session: str, path: str, token: str, ttl_seconds: float = 300.0) -> dict:
        """Extend the lease of an active claim."""
        return await run(gw.renew_claim, session, path, token, ttl_seconds)

    @mcp.tool()
    async def claims_status(at_seq: int | None = None) -> dict:
        """Active claims now, or as they were after step at_seq. Also states what the gateway can and cannot enforce."""
        return await run(gw.claims_status, at_seq)

    return mcp


class BearerAuth:
    """ASGI middleware: every HTTP request must carry `Authorization: Bearer <token>`."""

    def __init__(self, app, token: str):
        self.app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self._expected):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain"), (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": b"missing or invalid bearer token"})
                return
        await self.app(scope, receive, send)


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket() as s:
        s.bind((host, 0))
        return s.getsockname()[1]


class GatewayServer:
    """Runs the HTTP gateway in a background thread (used by `demo`) or in the foreground (`serve`)."""

    def __init__(self, gw: Gateway, host: str = "127.0.0.1", port: int = 0, token: str | None = None, tools: set[str] | None = None):
        self.gw = gw
        self.host = host
        self.port = port or free_port(host)
        self.token = token or secrets.token_urlsafe(24)
        self.mcp = build_mcp(gw, host, self.port, tools)
        app = BearerAuth(self.mcp.streamable_http_app(), self.token)
        self._server = uvicorn.Server(uvicorn.Config(app, host=host, port=self.port, log_level="warning", loop="none",
                                                     lifespan="on"))
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/mcp"

    def start(self, timeout: float = 15.0) -> None:
        if sys.platform == "win32":  # the default Proactor loop logs spurious ConnectionResetError on socket close
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        self._thread = threading.Thread(target=self._server.run, name="gateway-http", daemon=True)
        self._thread.start()
        deadline = time.time() + timeout
        while not self._server.started:
            if not self._thread.is_alive() or time.time() > deadline:
                raise RuntimeError("gateway HTTP server failed to start")
            time.sleep(0.05)

    def serve_forever(self) -> None:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        self._server.run()

    def stop(self) -> None:
        self._server.should_exit = True
        if self._thread:
            self._thread.join(timeout=10)
