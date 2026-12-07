"""The README tells an auditor agent to attach `relate serve --read-only --mcp stdio` to the committed recording."""
import json
import subprocess
from pathlib import Path

import pytest

from blackbox import relatecli

FLIGHT = Path(__file__).resolve().parents[1] / "stores" / "demo-flight.rl"
pytestmark = pytest.mark.skipif(relatecli.find_relate() is None or not FLIGHT.exists(), reason="relate CLI or recording missing")


def rpc(proc, message):
    proc.stdin.write(json.dumps(message) + "\n")
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())


def test_read_only_mcp_auditor_can_query_the_recording_and_cannot_write():
    proc = subprocess.Popen([relatecli.find_relate(), "serve", "--read-only", "--mcp", "stdio", "--database", str(FLIGHT)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env=relatecli.env())
    try:
        init = rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "auditor-test", "version": "0"}}})
        assert init["result"]["serverInfo"]["name"] == "relate-mcp"
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        tools = {t["name"] for t in rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]}
        assert tools == {"read_cypher", "get_schema"}  # no write_cypher in read-only mode
        res = rpc(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "read_cypher", "arguments": {"statement":
                "MATCH (s:Step)-[b:BLOCKED_BY]->(i:Invariant) RETURN count(b) AS blocked, collect(DISTINCT s.seq) AS seqs"}}})
        body = json.loads(res["result"]["content"][0]["text"])
        assert body["rows"] == [{"blocked": 2, "seqs": [8]}]
    finally:
        proc.kill()
        proc.wait(timeout=10)
