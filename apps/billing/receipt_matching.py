"""Conservative, advisory classification of bank payment text."""

import re
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from contextvars import ContextVar

from apps.members.models import Guardian, Member


def _normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


@dataclass
class _FamilyIndex:
    guardians: dict[str, list[int]] = field(default_factory=lambda: defaultdict(list))
    children: dict[int, list[int]] = field(default_factory=lambda: defaultdict(list))
    names: dict[str, list[tuple[re.Pattern[str], int]]] = field(
        default_factory=lambda: defaultdict(list)
    )


_cache: ContextVar[_FamilyIndex | None] = ContextVar(
    "receipt_matching_cache", default=None
)


@contextmanager
def matching_session():
    """Index only the names used in this import, then discard the index."""
    index = _FamilyIndex()
    for guardian in (
        Guardian.objects.exclude(first_name="")
        .exclude(family_name="")
        .only("pk", "first_name", "family_name")
    ):
        index.guardians[_normalize(guardian.display_name)].append(guardian.pk)
    for member in Member.objects.only("pk", "full_name", "guardian_id"):
        index.children[member.guardian_id].append(member.pk)
        name = _normalize(member.full_name)
        first = re.search(r"\w+", name)
        if first and len(name.split()) >= 2:
            index.names[first.group()].append(
                (re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)"), member.pk)
            )
    token = _cache.set(index)
    try:
        yield
    finally:
        _cache.reset(token)


def classify(payer: str, purpose: str) -> dict:
    payer_name = _normalize(payer)
    text = _normalize(purpose)
    data = _cache.get()
    if data is None:
        with matching_session():
            return classify(payer, purpose)
    guardians = data.guardians.get(payer_name, []) if payer_name else []
    family = data.children.get(guardians[0], []) if len(guardians) == 1 else []
    named = [
        pk
        for word in set(re.findall(r"\w+", text))
        for pattern, pk in data.names.get(word, [])
        if pattern.search(text)
    ]
    if len(named) == 1 and (not family or named[0] in family):
        members = named
    else:
        members = sorted(family)
    conflict = (
        len(guardians) > 1
        or len(named) > 1
        or (named and family and named[0] not in family)
    )
    other = bool(
        re.search(
            r"\b(ziedojum\w*|sponsor\w*|finansējum\w*|dotācij\w*|grants?)\b", text
        )
    )
    invoice = bool(
        re.search(r"\b(treniņ\w*|biedru\s+nauda|dalības\s+maksa|rēķin\w*)\b", text)
    )
    event = bool(re.search(r"\b(turnīr\w*|nometn\w*|sacensīb\w*)\b", text))
    if conflict or event or (other and invoice):
        explanation = (
            "Norādīts pasākums. Pārbaudiet, vai ir atbilstošs rēķins."
            if event
            else "Maksājuma dati ir pretrunīgi."
        )
        return {
            "conflict": True,
            "kind": "unknown",
            "reason": "Zema pārliecība. " + explanation,
            "members": [],
        }
    if other:
        return {
            "kind": "other",
            "reason": "Vidēja pārliecība, mērķis norāda uz citiem ieņēmumiem",
            "members": members,
        }
    if invoice:
        return {
            "kind": "invoice",
            "reason": "Vidēja pārliecība, mērķis norāda uz rēķinu",
            "members": members,
        }
    return {
        "kind": "unknown",
        "reason": (
            "Zema pārliecība. Iespējama sakritība ar ģimeni, rēķins nav norādīts."
            if members
            else "Zema pārliecība. Maksājuma mērķis nav skaidrs."
        ),
        "members": members,
    }
