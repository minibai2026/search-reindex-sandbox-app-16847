"""Baseline smoke entrypoint: summarise the synthetic v1 bundle."""
import json
from .fixtures import make_old_index


def main():
    old = make_old_index()
    live = sum(1 for d in old["docs"] if not d["deleted"])
    print(json.dumps({
        "format": old["format"], "version": old["version"],
        "tokenizer": old["tokenizer"], "documents": len(old["docs"]),
        "live_documents": live, "segments": len(old["segments"]),
        "migration": "pending",
    }, sort_keys=True))


if __name__ == "__main__":
    main()
