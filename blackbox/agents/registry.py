"""The roster of scripted agent policies, in start order. All run concurrently as separate OS processes."""
from __future__ import annotations

import importlib

from blackbox.agents.common import Policy

# Start order only; the processes run at the same time and coordinate through the graph.
ROLES = ["verifier", "patcher", "investigator"]


def load(role: str) -> Policy:
    return importlib.import_module(f"blackbox.agents.{role}").POLICY


def all_policies() -> list[Policy]:
    return [load(r) for r in ROLES]
