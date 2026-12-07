"""Whether a plan carries a machine-checked completeness clause.

The daily runner's review used to ask this with a literal-word regex
over the plan text (covers|indexes|accounts). That rejects plans
whose Then clause the harness parses as a genuine indexes check but
which never use the literal word, and accepts plans that merely
mention the word in prose with every Then on trust. Ask the
harness's own parser instead: a plan carries a completeness check
when any Then clause parses to the indexes or accounts_for verifier,
the two verifiers that express completeness over a gathered set.
The retired covers clause parses to nothing, so it never counts.
"""
from __future__ import annotations

from . import gherkin
from . import verify as _verify

_COMPLETENESS_VERIFIERS = frozenset({"indexes", "accounts_for"})


def plan_carries_completeness_check(plan_text: str) -> bool:
    """True when any Then clause in the plan parses to a completeness
    verifier (indexes or accounts_for). Unparseable plan text carries
    no check."""
    parsed_plan, _parse_error = gherkin.parse_feature(plan_text)
    if parsed_plan is None:
        return False
    for step in parsed_plan.steps:
        for clause in step.then:
            parsed = _verify.parse_then(clause)
            if parsed is not None and parsed[0] in _COMPLETENESS_VERIFIERS:
                return True
    return False
