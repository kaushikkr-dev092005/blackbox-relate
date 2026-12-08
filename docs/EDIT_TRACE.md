# Record file edits from your tool

The [capture example](../examples/capture_config.py) reads and writes a real configuration file in a temporary directory. Run `python examples/capture_config.py` to print the ordered events. Both agents read before either writes. Each keeps its own copy of the version it read.

Export a UTF-8 JSON object with `format` set to `blackbox-edits/1`, an `initial_files` object mapping file paths to their starting text, and a nonempty `events` array. Use a consistent logical path for each file. Supply all writes to those files in the order they took effect. This format covers one shared workspace. A trace with gaps cannot establish the head at write time. [Complete example](../examples/config-race.json)

Each event has a `kind`, an `agent` name and a `path` from `initial_files`. Event numbers start at 1. Each file starts at version 0 and every successful write increments that file’s version once.

| Kind | Fields |
|---|---|
| `read` | `observed_version` is the version the agent actually received. A cached read may report an older version. |
| `write` | `content` is the complete resulting text. `base_version` is the version used to prepare the edit. `read_seq` identifies the earlier read of this file by this agent that supplied the base. |

Omit an unknown provenance field or use JSON `null`. Preserve the distinction between an observed version and the head at write time. The importer rejects contradictory references before writing the run. It stores the supplied content and records import time on the events.

```sh
python -m blackbox record --events examples/config-race.json --run config-race --store runs/config.rl
python -m blackbox edit-bases config-race --store runs/config.rl
```

**Did an edit use an outdated read?** The second command opens the store read-only and follows the write, its declared base, the cited read and the version the write replaced. Edit 3 reports **current read**. Edit 4 reports **outdated read** because its base and observed version are both 0 while its previous head is 1. Omitting the observed version, write base, or read reference yields **insufficient evidence**. Run IDs must be unique in a store. Use a new ID for another capture.
