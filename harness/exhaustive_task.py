"""The one definition of an exhaustive task.

Discovery steering and the unaccounted_file plan lint must agree on
which tasks ask for an account of everything in scope: discovery
decides whether sampling is acceptable, and the lint decides whether
a workspace file mentioned nowhere is worth a warning at approval.
The cue used to live as a copy of the same regex in each place, and
both copies keyed on file vocabulary only, so a task phrased in
domain words ("the year for each appliance", issue #96) got sampling
discovery and a silent lint, and the omitted record reached a false
done. One shared definition keeps the two decisions from drifting
apart again.
"""
from __future__ import annotations

import re

_LISTING_TASK = re.compile(
    r"\b(?:list|listing|inventory|index|catalogue|catalog)\b",
    re.IGNORECASE,
)
_FILE_SCOPE = re.compile(
    r"\b(?:all|every|each)\b[^.\n]{0,40}"
    r"\b(?:files?|documents?|papers?|records?)\b",
    re.IGNORECASE,
)
# A quantifier over a domain noun: "each appliance", "every vehicle",
# "each of the appliances", "all appliances". The noun is captured so
# temporal and abstract quantifiers can be told apart from items a
# workspace record could be about.
_DETERMINER = r"(?:the|my|your|these|those)\s+"
_DOMAIN_SCOPE = re.compile(
    rf"\b(?:each|every)\s+(?:one\s+of\s+(?:{_DETERMINER})?"
    rf"|of\s+(?:{_DETERMINER})?)?"
    r"([a-z][a-z_-]*)"
    rf"|\ball\s+(?:of\s+)?(?:{_DETERMINER})?([a-z][a-z_-]*s)\b",
    re.IGNORECASE,
)

# Words a quantifier can govern without asking for an account of
# workspace items: pronouns, time, procedure, and money units.
# "every morning" and "each day" are schedules, not scope.
_NON_DOMAIN_NOUNS = {
    "one", "other", "thing", "things", "way", "ways",
    "morning", "mornings", "afternoon", "afternoons",
    "evening", "evenings", "night", "nights",
    "day", "days", "week", "weeks", "month", "months",
    "year", "years", "time", "times",
    "hour", "hours", "minute", "minutes", "second", "seconds",
    "step", "steps",
    "dollar", "dollars", "cent", "cents",
}


def _quantifies_a_domain_noun(task_text: str) -> bool:
    """True when the task quantifies over a kind of thing, as in
    "the year for each appliance" or "all appliances"."""
    for domain_match in _DOMAIN_SCOPE.finditer(task_text):
        quantified_noun = (domain_match.group(1)
                           or domain_match.group(2) or "").lower()
        if quantified_noun not in _NON_DOMAIN_NOUNS:
            return True
    return False


def task_asks_for_exhaustive_account(task: str) -> bool:
    """True when the task asks for an account of everything in scope:
    a list, inventory, index, or catalogue; all, every, or each of
    the files (or documents, papers, records); or a quantifier over
    a domain noun, because users phrase exhaustive requests in
    domain words, not file words (issue #96). Those tasks make every
    root-level file potentially in scope, so discovery for them must
    be exhaustive rather than a sample, and a root file mentioned
    nowhere in the task or plan is unaccounted for. Category,
    strategy, and value tasks carry none of these cues and keep
    sampling."""
    task_text = task or ""
    return bool(
        _LISTING_TASK.search(task_text)
        or _FILE_SCOPE.search(task_text)
        or _quantifies_a_domain_noun(task_text)
    )
