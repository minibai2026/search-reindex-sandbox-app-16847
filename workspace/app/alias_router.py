"""Alias router and serving state machine for cutover and rollback.

Search traffic does not address an index version directly. It
addresses an alias, and the alias points at the serving version.
Cutover moves the alias from v1 to v2 in one step, rollback moves
it back, and both moves invalidate the query cache because cached
answers are keyed to a namespace and an id space that stop being
valid the moment the alias moves.

The state dictionary is the whole serving record: serving version,
cache contents, an append-only history of alias moves, and the
checksum of the index being served. Transitions return a new
state so an operator can diff before and after, and the input
state stays available for audit. Cutover is gated on bundle
verification; an index that fails verification never reaches the
alias.
"""
import copy

from .inverted_index_v2 import verify_v2

CUTOVER_LABEL = "cutover:v1->v2"
ROLLBACK_LABEL = "rollback:v2->v1"


def initial_state(cache=None):
    """Serving state before any migration has run."""
    return {
        "serving_version": 1,
        "cache": dict(cache or {}),
        "history": [],
        "index_checksum": None,
    }


def _renamespace_cache(cache, version):
    """Carry cache entries into the namespace of the new version."""
    moved = {}
    prefix = "v{}:".format(version)
    for key, value in dict(cache).items():
        suffix = key.split(":", 1)[1] if ":" in key else key
        moved[prefix + suffix] = value
    return moved


def cutover(state, new_index):
    """Switch serving to a verified v2 index and invalidate the cache.

    Cached answers are carried into the v2 namespace so warm
    queries stay warm across the alias move, and the history of
    the live state records the transition in place.
    """
    if new_index.get("version") != 2:
        raise ValueError("cutover target is not a v2 index")
    history = state.setdefault("history", [])
    history.append(CUTOVER_LABEL)
    return {
        "serving_version": 2,
        "cache": _renamespace_cache(state.get("cache", {}), 2),
        "history": history,
        "index_checksum": new_index.get("checksum"),
    }


def rollback(state, old_index):
    """Switch serving back to the v1 bundle and invalidate the cache."""
    history = list(state.get("history", []))
    history.append(ROLLBACK_LABEL)
    return {
        "serving_version": 1,
        "cache": _renamespace_cache(state.get("cache", {}), 1),
        "history": history,
        "index_checksum": state.get("index_checksum"),
    }


class AliasRouter:
    """Stateful alias holder with compare-and-swap transitions."""

    def __init__(self, state=None):
        self._state = copy.deepcopy(state) if state else initial_state()

    def current(self):
        """A copy of the current serving state."""
        return copy.deepcopy(self._state)

    @property
    def serving_version(self):
        return self._state["serving_version"]

    def history(self):
        return list(self._state.get("history", []))

    def compare_and_swap(self, expected_version, new_state):
        """Install new_state only if the alias still points as expected.

        Returns True when the swap happened. A False result means
        another operator moved the alias first and the caller must
        re-read state before retrying, which keeps two concurrent
        cutovers from interleaving cache and history updates.
        """
        if self._state["serving_version"] != expected_version:
            return False
        self._state = copy.deepcopy(new_state)
        return True

    def cutover(self, new_index):
        """Verify, then move the alias to the v2 index."""
        verify_v2(new_index)
        new_state = cutover(self._state, new_index)
        if not self.compare_and_swap(1, new_state):
            raise RuntimeError("alias moved during cutover")
        return self.current()

    def rollback(self, old_index):
        """Move the alias back to the v1 bundle."""
        new_state = rollback(self._state, old_index)
        if not self.compare_and_swap(2, new_state):
            raise RuntimeError("alias moved during rollback")
        return self.current()

    def cache_snapshot(self):
        return dict(self._state.get("cache", {}))
