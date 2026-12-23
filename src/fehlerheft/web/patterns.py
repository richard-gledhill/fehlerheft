"""The Patterns screen: every recurring mistake with its counts, and one pattern in detail (FR4, FR4.2).

``GET /patterns`` draws the list. ``GET /patterns/{key}`` shows one pattern: HTMX swaps only the detail panel in,
and the same address opened as a page shows the list with that pattern selected. Filtering and searching the list
happen in the browser (``static/patterns.js``), on the rows rendered here.

Only accepted mistakes count: a pattern with none is neither listed nor has a page.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from fastapi import APIRouter, Request, Response
from fastapi.responses import HTMLResponse

from fehlerheft import memory
from fehlerheft.store import Mistake, NotFoundError, Pattern, PatternMistake
from fehlerheft.web.common import category_names, is_htmx, render, settings_of, store_of
from fehlerheft.web.marking import correction_spans, pieces

__all__ = ["router"]

# region Constants and types

router = APIRouter()

_EXAMPLES_SHOWN = 3
# The same address answers with a fragment or a page, so a browser cache must keep the two apart.
_VARY = {"Vary": "HX-Request, HX-History-Restore-Request"}


@dataclass(frozen=True)
class _Row:
    """A pattern as the list and the detail panel show it."""

    pattern: Pattern
    category_name: str
    latest: Mistake | None
    """The latest accepted mistake: the row's example and, by its explanation, the rule. ``None`` when every session
    with one was deleted and its counts were kept; the pattern's own example and description then stand in."""
    recent: tuple[tuple[int, int], ...]
    """Session id and accepted mistakes in each of the last decided reviews, oldest first."""
    focus: bool
    url: str


@dataclass(frozen=True)
class _Example:
    """One accepted mistake in the learner's sentence, both sentences split at the span."""

    session_id: int
    said: tuple[tuple[str, bool], ...]
    fixed: tuple[tuple[str, bool], ...]
    missing: str
    """The span to change when it is not in the sentence, else empty."""


# endregion

# region Public API


@router.get("/patterns", response_class=HTMLResponse, name="show_patterns")
def show_patterns(request: Request) -> Response:
    """Show every pattern with an accepted mistake, most often wrong first, and the mistakes per category."""
    return _page(request, _rows(request), None)


@router.get("/patterns/{pattern_key:path}", response_class=HTMLResponse, name="show_pattern")
def show_pattern(request: Request, pattern_key: str) -> Response:
    """Show one pattern's rule and the learner's own examples of it.

    Raises:
        NotFoundError: No listed pattern has this key (404).
    """
    rows = _rows(request)
    selected = next((row for row in rows if row.pattern.pattern_key == pattern_key), None)
    if selected is None:
        msg = "No such pattern."
        raise NotFoundError(msg)
    # A history restore that missed HTMX's cache swaps the whole body, so it needs the page.
    if is_htmx(request) and request.headers.get("hx-history-restore-request") != "true":
        context = {**_detail(request, selected), "fragment": True}
        return render(request, "_pattern_detail.html", context, headers=_VARY)
    return _page(request, rows, selected)


# endregion

# region Helpers


def _rows(request: Request) -> list[_Row]:
    store = store_of(request)
    patterns = sorted(store.list_patterns(accepted_only=True), key=lambda p: (-p.times_wrong, p.pattern_key))
    names = category_names(request)
    latest = store.latest_accepted_mistakes(p.pattern_key for p in patterns)
    kept = store.patterns_with_kept_mistakes()
    recent = store.recent_pattern_counts()
    focus = {p.pattern_key for p in memory.top_focus_patterns(store, settings_of(request), request.app.state.clock())}
    return [
        _Row(
            pattern=p,
            category_name=names.get(p.category_key, p.category_key),
            latest=latest.get(p.pattern_key),
            recent=tuple(zip(recent.session_ids, recent.for_pattern(p.pattern_key), strict=True)),
            focus=p.pattern_key in focus,
            url=f"/patterns/{quote(p.pattern_key, safe='')}",
        )
        for p in patterns
        # Without either, a decision made in another tab between the reads has left it no mistake.
        if p.pattern_key in latest or p.pattern_key in kept
    ]


def _detail(request: Request, row: _Row | None) -> dict[str, object]:
    """What the detail panel needs; ``None`` draws the empty panel."""
    if row is None:
        return {"selected": None}
    examples = [_example(found) for found in store_of(request).pattern_mistakes(row.pattern.pattern_key)]
    return {"selected": row, "examples": examples[:_EXAMPLES_SHOWN], "more": examples[_EXAMPLES_SHOWN:]}


def _example(found: PatternMistake) -> _Example:
    said, fixed = correction_spans(found.turn_text, found.mistake)
    return _Example(
        found.session_id,
        pieces(found.turn_text, [said] if said else []),
        pieces(found.mistake.corrected_sentence, [fixed] if fixed else []),
        "" if said else found.mistake.original_span,
    )


def _page(request: Request, rows: list[_Row], selected: _Row | None) -> Response:
    store = store_of(request)
    names = category_names(request)
    counts = store.category_counts()
    categories = sorted(
        ((key, names.get(key, key), count) for key, count in counts.items()), key=lambda c: (-c[2], c[1])
    )
    context = {
        "rows": rows,
        "categories": categories,
        "total": sum(counts.values()),
        # One scale for the whole table, so that the bars of two patterns compare.
        "most": max((count for row in rows for _, count in row.recent), default=0),
        **_detail(request, selected),
    }
    return render(request, "patterns.html", context, headers=_VARY)


# endregion
