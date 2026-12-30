"""Tokenizer profiles and the synonym graph for the reindex task.

Two tokenizer generations exist side by side during the migration.
The v1 profile lower-cases raw tokens and knows nothing about the
v2 synonym graph, which is why the stored v1 statistics describe
surface forms instead of canonical terms. The v2 profile strips
whitespace, lower-cases, and maps every surface form through the
synonym graph to its canonical term before anything is counted.

The ordering of those steps is load-bearing. Document frequencies,
term frequencies, postings, cache keys and shadow comparison all
consume the output of this module, so a surface form that slips
through unmapped splits one term into two dictionary entries and
every downstream statistic drifts with it.
"""
import re
from collections import Counter

_WORD = re.compile(r"[a-z0-9]+")


class SynonymGraph:
    """Surface-form to canonical-term mapping with chain resolution.

    The graph may contain chains, where a canonical term is itself
    a surface form of another term. Resolution follows the chain
    until it reaches a term that maps to itself or is absent from
    the graph, and it stops on cycles instead of looping forever.
    Keys and values are stored lower-cased so lookups never depend
    on the casing of the configuration that produced the graph.
    """

    def __init__(self, mapping=None):
        self._mapping = {}
        for surface, canonical in dict(mapping or {}).items():
            key = str(surface).strip().lower()
            value = str(canonical).strip().lower()
            if key and value and key != value:
                self._mapping[key] = value

    def resolve(self, term):
        """Return the canonical form of one already cleaned term."""
        seen = set()
        current = term
        while current in self._mapping and current not in seen:
            seen.add(current)
            current = self._mapping[current]
        return current

    def canonical(self, raw):
        """Clean one raw token and resolve it to canonical form."""
        cleaned = str(raw).strip().lower()
        if not cleaned:
            return ""
        return self.resolve(cleaned)

    def surfaces(self):
        """Return the sorted surface forms known to the graph."""
        return sorted(self._mapping)

    def as_dict(self):
        """Return a plain dictionary copy of the graph."""
        return dict(sorted(self._mapping.items()))

    def __contains__(self, term):
        return term in self._mapping

    def __len__(self):
        return len(self._mapping)


class Tokenizer:
    """One tokenizer profile bound to a synonym graph.

    The profile name is recorded in the bundle it produces, so a
    reader can tell which cleanup rules a segment was built with.
    Document normalization preserves duplicate terms because term
    frequency depends on them. Query normalization is a separate
    path: a query term repeated by the caller must still score
    once, and cache keys need a stable term order.
    """

    def __init__(self, profile, synonyms=None):
        self.profile = profile
        self.graph = SynonymGraph(synonyms)

    def normalize(self, tokens):
        """Normalize document tokens under this profile.

        Cleanup order is strip, lower-case, then synonym mapping,
        so upper-case and padded surface forms land on the same
        canonical term as their stored form. Duplicates survive
        because term frequency is counted from this stream.
        """
        out = []
        for token in tokens:
            cleaned = str(token).strip().lower()
            if not cleaned:
                continue
            out.append(self.graph.resolve(cleaned))
        return out

    def normalize_query(self, tokens):
        """Normalize query tokens for scoring and cache keys.

        Query terms are de-duplicated and sorted, so a repeated
        term scores once and every spelling of the same query
        produces the same cache key.
        """
        return sorted(set(self.normalize(tokens)))

    def tokenize_text(self, text):
        """Split free text into normalized terms."""
        words = _WORD.findall(str(text).lower())
        return self.normalize(words)

    def term_frequencies(self, tokens):
        """Count normalized term frequencies for one document."""
        return Counter(self.normalize(tokens))

    def cache_key(self, version, tokens):
        """Build the version-namespaced cache key for a query."""
        terms = self.normalize_query(tokens)
        return "v{}:".format(version) + " ".join(terms)


def normalize_tokens(tokens, synonyms):
    """Normalize tokens under the v2 profile and synonym graph."""
    return Tokenizer("tok-v2", synonyms).normalize(tokens)


def query_terms(tokens, synonyms):
    """Return the normalized query terms used for scoring."""
    return Tokenizer("tok-v2", synonyms).normalize_query(tokens)


def build_cache_key(version, tokens, synonyms=None):
    """Return the cache key for a query under one index version."""
    return Tokenizer("tok-v2", synonyms).cache_key(version, tokens)


def vocabulary_of(documents, synonyms):
    """Return the sorted canonical vocabulary of token lists."""
    tokenizer = Tokenizer("tok-v2", synonyms)
    terms = set()
    for tokens in documents:
        terms.update(tokenizer.normalize(tokens))
    return sorted(terms)
