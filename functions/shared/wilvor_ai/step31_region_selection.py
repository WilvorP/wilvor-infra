"""Host selection of one U.S. state from the user text.

Matching uses the vendored state names and uppercase postal codes. It does
not geocode cities, and it does not read a model region hint.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from wilvor_operational.regions import load_us_states_dataset, resolve_region


class RegionSelectionState(str, Enum):
    RESOLVED = "RESOLVED"
    UNRESOLVED = "UNRESOLVED"
    AMBIGUOUS = "AMBIGUOUS"
    CITY_EXPRESSION = "CITY_EXPRESSION"


@dataclass(frozen=True)
class UserRegionSelection:
    """One host region decision. ``model_hint_used`` stays false."""

    state: RegionSelectionState
    user_text: str
    matched_text: str | None
    region_code: str | None
    region_name: str | None
    distinct_codes: tuple[str, ...]
    model_hint_used: bool = False

    def __post_init__(self) -> None:
        if self.model_hint_used is not False:
            raise ValueError("model_region_hint_is_not_authority")
        if self.state is RegionSelectionState.RESOLVED:
            if self.region_code is None or self.region_name is None:
                raise ValueError("resolved_region_missing_identity")
            if self.distinct_codes != (self.region_code,):
                raise ValueError("resolved_region_is_not_singular")
        else:
            if self.region_code is not None or self.region_name is not None:
                raise ValueError("unresolved_region_has_identity")


def select_user_region(
    user_text: str,
    *,
    model_region_hint: str | None = None,
) -> UserRegionSelection:
    """Return the one state named by the user.

    ``model_region_hint`` is accepted so callers can show it was ignored.
    It is not read.
    """

    del model_region_hint
    text = user_text if isinstance(user_text, str) else ""
    dataset = load_us_states_dataset()
    spans: list[tuple[int, int, str]] = []
    names = sorted((region.name for region in dataset.regions), key=len, reverse=True)
    for name in names:
        pattern = re.compile(r"\b" + re.escape(name) + r"\b", re.IGNORECASE)
        for match in pattern.finditer(text):
            span = match.span()
            if _overlaps(span, spans):
                continue
            spans.append((span[0], span[1], name))
    for match in re.finditer(r"\b[A-Z]{2}\b", text):
        code = match.group(0)
        if code not in dataset.by_code:
            continue
        span = match.span()
        if _overlaps(span, spans):
            continue
        spans.append((span[0], span[1], dataset.by_code[code].name))
    if any(_followed_by_city(text, end) for _start, end, _name in spans):
        return UserRegionSelection(
            state=RegionSelectionState.CITY_EXPRESSION,
            user_text=text,
            matched_text=None,
            region_code=None,
            region_name=None,
            distinct_codes=(),
        )
    ordered = sorted(spans, key=lambda item: item[0])
    codes: list[str] = []
    labels: list[str] = []
    for _start, _end, name in ordered:
        resolution = resolve_region(name)
        if not resolution.resolved or resolution.region is None:
            continue
        code = resolution.region.code
        if code not in codes:
            codes.append(code)
            labels.append(resolution.region.name)
    if not codes:
        return UserRegionSelection(
            state=RegionSelectionState.UNRESOLVED,
            user_text=text,
            matched_text=None,
            region_code=None,
            region_name=None,
            distinct_codes=(),
        )
    if len(codes) > 1:
        return UserRegionSelection(
            state=RegionSelectionState.AMBIGUOUS,
            user_text=text,
            matched_text=None,
            region_code=None,
            region_name=None,
            distinct_codes=tuple(codes),
        )
    return UserRegionSelection(
        state=RegionSelectionState.RESOLVED,
        user_text=text,
        matched_text=labels[0],
        region_code=codes[0],
        region_name=labels[0],
        distinct_codes=(codes[0],),
    )


def _followed_by_city(text: str, end: int) -> bool:
    """A state name plus City is a city phrase, not a statewide request."""

    return re.match(r"\s+city\b", text[end:], re.IGNORECASE) is not None


def _overlaps(span: tuple[int, int], taken: list[tuple[int, int, str]]) -> bool:
    start, end = span
    return any(not (end <= existing[0] or start >= existing[1]) for existing in taken)


__all__ = [
    "RegionSelectionState",
    "UserRegionSelection",
    "select_user_region",
]
