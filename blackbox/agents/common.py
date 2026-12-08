"""Shared plumbing for agent processes: an MCP client over streamable HTTP and a compact live log."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass

from mcp import ClientSession
import httpx
from mcp.client.streamable_http import streamable_http_client

logging.getLogger().setLevel(logging.WARNING)
THINK_TIME = float(os.environ.get("BLACKBOX_THINK_TIME", "0.35"))
POLL_EVERY = 0.25
WAIT_LIMIT = 120.0


@dataclass(frozen=True)
class Policy:
    """The contract for a scripted agent.

    A policy is a role name plus an async function `run(client) -> exit code`. The function may only act through
    the gateway's MCP tools (`client.call`, `client.read`, `client.wait_for`), so every policy goes through the same
    guard and is recorded in the same graph. To add an agent: write a module in `blackbox/agents/` that defines
    `POLICY = Policy(...)`, ends with `run_policy(POLICY)` under `__main__`, and list its role in `registry.py`.
    """
    role: str
    description: str
    run: Callable[["Client"], Awaitable[int]]


class ToolFailed(RuntimeError):
    pass


def log(role: str, seq: int | str, kind: str, message: str) -> None:
    """One line per event: `[#003] investigator  lock  ...`. Plain text; the orchestrator adds colour."""
    tag = f"#{seq:03d}" if isinstance(seq, int) else "#---"
    first, *rest = message.splitlines() or [""]
    print(f"[{tag}] {role:<12} {kind:<9} {first}", flush=True)
    for line in rest:
        print(f"{'':>7}{'':<12} {'':<9} {line}", flush=True)


class Client:
    def __init__(self, role: str):
        self.role = role
        self.url = os.environ["BLACKBOX_URL"]
        self._token = os.environ["BLACKBOX_TOKEN"]
        self._stack = AsyncExitStack()
        self.session: ClientSession | None = None
        self.head_seq = 0

    async def __aenter__(self) -> "Client":
        http = await self._stack.enter_async_context(
            httpx.AsyncClient(trust_env=httpx.URL(self.url).host not in {"127.0.0.1", "::1", "localhost"},
                              headers={"Authorization": f"Bearer {self._token}"}, timeout=httpx.Timeout(60.0, read=300.0)))
        read, write, _ = await self._stack.enter_async_context(streamable_http_client(self.url, http_client=http))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        return self

    async def __aexit__(self, *exc) -> None:
        await self._stack.aclose()

    async def call(self, tool: str, **args) -> dict:
        assert self.session is not None
        result = await self.session.call_tool(tool, args)
        text = "".join(getattr(c, "text", "") for c in result.content)
        if result.isError:
            raise ToolFailed(f"{tool}: {text}")
        data = json.loads(text) if text else {}
        self.head_seq = max(self.head_seq, data.get("head_seq", 0))
        return data

    async def read(self, statement: str, **parameters) -> list[dict]:
        out = await self.call("read_cypher", statement=statement, parameters=parameters or None)
        if out.get("truncated"):
            raise ToolFailed("result truncated; narrow the query")
        return out["rows"]

    async def wait_for(self, what: str, statement: str, **parameters) -> list[dict]:
        """Poll the graph until the statement returns at least one row."""
        log(self.role, self.head_seq, "wait", f"waiting for {what}")
        deadline = time.time() + WAIT_LIMIT
        while time.time() < deadline:
            rows = await self.read(statement, **parameters)
            if rows:
                return rows
            await asyncio.sleep(POLL_EVERY)
        raise ToolFailed(f"timed out waiting for {what}")


async def think() -> None:
    await asyncio.sleep(THINK_TIME)


def run_policy(policy: Policy) -> int:
    return run_agent(policy.role, policy.run)


def run_agent(role: str, main) -> int:
    """Run `async main(client)`; return a process exit code."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    async def wrapper() -> int:
        async with Client(role) as client:
            return await main(client)
    try:
        return asyncio.run(wrapper())
    except ToolFailed as exc:
        print(f"[#---] {role:<12} ERROR     {exc}", flush=True)
        return 1
