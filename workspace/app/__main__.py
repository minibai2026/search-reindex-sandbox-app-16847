"""Baseline smoke entrypoint: summarise the synthetic v1 bundle.

Running ``python3 -m app`` from the workspace directory prints one
JSON line describing the starting state: bundle version, tokenizer,
document and segment counts, the live and tombstoned split, the
stale statistics that must not be trusted, and the migration plan
the orchestration facade derives from the bundle. It performs no
migration and writes nothing, so it is safe as a container health
probe and as the first look at the task.
"""
import json

from . import MODULES, PACKAGE_VERSION
from .fixtures import make_old_index, make_queries
from .migrate import migration_plan


def summarise():
    """Return the starting-state summary as a plain dictionary."""
    old = make_old_index()
    queries = make_queries()
    plan = migration_plan(old)
    live = sum(1 for doc in old["docs"] if not doc["deleted"])
    return {
        "package_version": PACKAGE_VERSION,
        "format": old["format"],
        "version": old["version"],
        "tokenizer": old["tokenizer"],
        "synonyms_version": old["synonyms_version"],
        "documents": len(old["docs"]),
        "live_documents": live,
        "tombstoned_documents": len(old["docs"]) - live,
        "segments": len(old["segments"]),
        "replay_queries": len(queries),
        "stale_doc_count": old["stats"]["doc_count"],
        "cache_entries": len(old["cache"]),
        "modules": list(MODULES),
        "plan": plan,
        "migration": "pending",
    }


def main():
    print(json.dumps(summarise(), sort_keys=True))


if __name__ == "__main__":
    main()
