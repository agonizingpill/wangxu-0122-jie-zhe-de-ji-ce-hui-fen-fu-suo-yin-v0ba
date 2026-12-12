"""Canonical place names used by roster scoring and field evidence.

The station's roster treats the short name and the full administrative name as
the same work area.  Storing the canonical name keeps scores, evidence and
sign-off aggregation from splitting one area into two.
"""
from domain.contract import require_text

ALIASES = {
    "柳湾": "柳湾",
    "柳湾测绘作业区": "柳湾",
}


def canonical(value):
    return ALIASES.get(value, value)


def names_for(value):
    """Every accepted spelling that resolves to the same canonical name."""
    target = canonical(value)
    spellings = {target}
    spellings.update(spelling for spelling, resolved in ALIASES.items() if resolved == target)
    return tuple(sorted(spellings))


def require_region(body, name="region"):
    return canonical(require_text(body, name))
