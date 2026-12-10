import asyncio
import json

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from blackbox.mcp_server import GatewayServer


def test_http_gateway_requires_the_bearer_token_and_serves_tools(gw):
    server = GatewayServer(gw)
    server.start()
    try:
        assert httpx.post(server.url, json={}).status_code == 401
        assert httpx.post(server.url, json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401

        async def go():
            headers = {"Authorization": f"Bearer {server.token}"}
            async with httpx.AsyncClient(headers=headers) as http, streamable_http_client(server.url, http_client=http) as (r, w, _):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    names = {t.name for t in (await s.list_tools()).tools}
                    res = await s.call_tool("read_cypher", {"statement": "MATCH (s:Symbol) RETURN count(s) AS c"})
                    bad = await s.call_tool("read_cypher", {"statement": "CREATE (:X {id: 'x'})"})
                    return names, json.loads(res.content[0].text), bad.isError
        names, out, bad_is_error = asyncio.run(go())
        assert {"read_cypher", "propose_edit", "lock_invariant", "record_test_run", "blast_radius", "check_edit", "claim_files", "release_claim", "renew_claim", "claims_status"} <= names
        assert out["rows"] == [{"c": 48}] and bad_is_error
    finally:
        server.stop()