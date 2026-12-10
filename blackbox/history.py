"""An incremental, transactional index of Git history (commits and the files each touched) in a Relate store.

Ingesting new commits appends only the commits the store has not seen, in one transaction per run: a failure halfway leaves the store as it
was. Ingesting twice adds nothing. Renames are followed (`git log -M`), so history of `a.py` continues under its new name; deletions are
kept as history but drop the file from the "current" files. If the branch moved so that the indexed tip is no longer an ancestor of the
new tip (a rebase, a force-push, another branch), the index is rebuilt from scratch, so the incremental result always equals a clean
rebuild at the same revision.

The index is the only input to co-change: `cochange(conn, ...)` reads it. Nothing here looks at file CONTENTS.
"""
from __future__ import annotations

import subprocess
from collections import defaultdict
from pathlib import Path

from blackbox.claims import COCHANGE_MAX_FILES_PER_COMMIT

BATCH = 300


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {out.stderr.strip()}")
    return out.stdout


def ensure_schema(conn) -> None:
    conn.execute("CREATE CONSTRAINT commit_id IF NOT EXISTS FOR (n:Commit) REQUIRE n.id IS UNIQUE")
    conn.execute("CREATE CONSTRAINT histmeta_id IF NOT EXISTS FOR (n:HistMeta) REQUIRE n.id IS UNIQUE")


def _log(repo: Path, rev_range: str, subdir: str) -> list[dict]:
    args = ["log", "--reverse", "--no-merges", "-M", "--name-status", "--format=@@%H%x1f%an%x1f%at", rev_range]
    if subdir:
        args += ["--", subdir]
    commits: list[dict] = []
    for block in _git(repo, *args).split("@@")[1:]:
        lines = [x for x in block.splitlines() if x.strip()]
        sha, author, at = lines[0].split("\x1f")
        touched = []
        for ln in lines[1:]:
            parts = ln.split("\t")
            status = parts[0][0]
            if status == "R" and len(parts) >= 3:
                touched.append({"path": parts[2], "status": "R", "old": parts[1]})
            elif len(parts) >= 2:
                touched.append({"path": parts[1], "status": status, "old": None})
        commits.append({"id": sha, "author": author, "at": int(at), "touched": touched})
    return commits


def _is_ancestor(repo: Path, a: str, b: str) -> bool:
    return subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", a, b], capture_output=True).returncode == 0


def ingest(conn, repo: Path | str, rev: str = "HEAD", subdir: str = "", fail_after: int | None = None) -> dict:
    """Bring the index up to `rev`. Returns {added, total, rebuilt, tip}. One transaction: all new commits or none."""
    repo = Path(repo)
    ensure_schema(conn)
    tip = _git(repo, "rev-parse", rev).strip()
    meta = conn.execute("MATCH (m:HistMeta {id: 'tip'}) RETURN m.sha AS sha, m.subdir AS subdir").fetchone()
    rebuilt = False
    conn.autocommit = False
    try:
        if meta is not None and (meta["subdir"] != subdir or not _is_ancestor(repo, meta["sha"], tip)):
            conn.execute("MATCH (c:Commit) DETACH DELETE c")
            conn.execute("MATCH (f:HFile) DETACH DELETE f")
            conn.execute("MATCH (m:HistMeta) DELETE m")
            meta, rebuilt = None, True
        if meta is not None and meta["sha"] == tip:
            conn.commit()
            return {"added": 0, "total": conn.execute("MATCH (c:Commit) RETURN count(c) AS n").single()["n"], "rebuilt": False, "tip": tip}
        new = _log(repo, f"{meta['sha']}..{tip}" if meta else tip, subdir)
        base = conn.execute("MATCH (c:Commit) RETURN coalesce(max(c.seq), -1) + 1 AS n").single()["n"]
        for i in range(0, len(new), BATCH):
            chunk = new[i:i + BATCH]
            conn.execute("UNWIND $c AS c CREATE (:Commit {id: c.id, author: c.author, at: c.at, seq: c.seq})",
                         {"c": [{**c, "seq": base + i + j} for j, c in enumerate(chunk)]})
            rows = [{"c": c["id"], "p": t["path"], "s": t["status"], "o": t["old"], "n": len(c["touched"])} for c in chunk for t in c["touched"]]
            if rows:
                conn.execute("UNWIND $r AS r MERGE (f:HFile {id: r.p}) WITH r, f MATCH (c:Commit {id: r.c}) "
                             "CREATE (c)-[:TOUCHED {status: r.s, old: r.o, files: r.n}]->(f)", {"r": rows})
            if fail_after is not None and i + BATCH >= fail_after:
                raise RuntimeError("injected failure halfway through ingest")
        conn.execute("MERGE (m:HistMeta {id: 'tip'}) SET m.sha = $s, m.subdir = $d", {"s": tip, "d": subdir})
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.autocommit = True
    total = conn.execute("MATCH (c:Commit) RETURN count(c) AS n").single()["n"]
    return {"added": len(new), "total": total, "rebuilt": rebuilt, "tip": tip}


def _identity(conn) -> dict[str, str]:
    """Map every historical path to the file's CURRENT name by following renames forward (a -> b -> c gives a: c, b: c)."""
    renames = [r.data() for r in conn.execute("MATCH (c:Commit)-[t:TOUCHED {status: 'R'}]->(f:HFile) RETURN t.old AS old, f.id AS new, c.seq AS seq ORDER BY seq").fetchall()]
    ident: dict[str, str] = {}
    for r in renames:
        for k, v in list(ident.items()):
            if v == r["old"]:
                ident[k] = r["new"]
        ident[r["old"]] = r["new"]
    return ident


def deleted_files(conn) -> set[str]:
    """Files whose last touch was a deletion (after following renames)."""
    ident = _identity(conn)
    last: dict[str, tuple[int, str]] = {}
    for r in conn.execute("MATCH (c:Commit)-[t:TOUCHED]->(f:HFile) RETURN f.id AS f, t.status AS s, c.seq AS seq ORDER BY seq").fetchall():
        d = r.data()
        last[ident.get(d["f"], d["f"])] = (d["seq"], d["s"])
    return {f for f, (_, s) in last.items() if s == "D"}


def commits(conn) -> list[dict]:
    """[{id, author, at, files (current names)}] in order, for commits that touched at most COCHANGE_MAX_FILES_PER_COMMIT files."""
    ident = _identity(conn)
    by: dict[str, dict] = {}
    for r in conn.execute("MATCH (c:Commit)-[t:TOUCHED]->(f:HFile) RETURN c.id AS id, c.author AS author, c.at AS at, c.seq AS seq, f.id AS f, t.status AS s ORDER BY seq").fetchall():
        d = r.data()
        c = by.setdefault(d["id"], {"id": d["id"], "author": d["author"], "at": d["at"], "seq": d["seq"], "files": set()})
        c["files"].add(ident.get(d["f"], d["f"]))
    return sorted(by.values(), key=lambda c: c["seq"])


def cochange(conn, until_seq: int | None = None, drop_deleted: bool = True) -> dict[frozenset, dict]:
    """Pairs of (current) files that changed together: support, confidence = support / min(commits touching each), and the commits."""
    gone = deleted_files(conn) if drop_deleted else set()
    per_file: dict[str, int] = defaultdict(int)
    pair: dict[frozenset, list[str]] = defaultdict(list)
    for c in commits(conn):
        if until_seq is not None and c["seq"] > until_seq:
            break
        files = sorted(f for f in c["files"] if f not in gone)
        if not 1 < len(files) <= COCHANGE_MAX_FILES_PER_COMMIT:
            continue
        for f in files:
            per_file[f] += 1
        for i, a in enumerate(files):
            for b in files[i + 1:]:
                pair[frozenset((a, b))].append(c["id"])
    out = {}
    for key, shas in pair.items():
        a, b = sorted(key)
        out[key] = {"support": len(shas), "confidence": round(len(shas) / min(per_file[a], per_file[b]), 3), "commits": [s[:10] for s in shas[:5]]}
    return out


def window(conn, files: set[str] | None = None) -> dict:
    cs = [c for c in commits(conn) if files is None or c["files"] & files]
    import datetime as dt
    if not cs:
        return {"commits": 0, "first": None, "last": None}
    iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat()  # noqa: E731
    return {"commits": len(cs), "first": iso(min(c["at"] for c in cs)), "last": iso(max(c["at"] for c in cs))}


def authors(conn, files: set[str], limit: int = 3) -> list[dict]:
    count: dict[str, int] = defaultdict(int)
    for c in commits(conn):
        if c["files"] & files:
            count[c["author"]] += 1
    return [{"author": a, "commits": n} for a, n in sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]]


def snapshot(conn) -> dict:
    """A comparable digest of the whole index, used to prove an incremental index equals a clean rebuild."""
    return {"commits": [(c["id"], c["author"], c["at"], sorted(c["files"])) for c in commits(conn)],
            "cochange": {tuple(sorted(k)): (v["support"], v["confidence"]) for k, v in cochange(conn).items()}, "deleted": sorted(deleted_files(conn))}
