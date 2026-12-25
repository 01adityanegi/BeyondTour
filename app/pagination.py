"""Bounded offset pagination and keyset/cursor pagination helpers."""

DEFAULT_PAGE_SIZE = 12
MAX_PAGE_SIZE = 50


def clamp_pagination(
    page: int | None,
    per_page: int | None,
    *,
    default_per_page: int = DEFAULT_PAGE_SIZE,
    max_per_page: int = MAX_PAGE_SIZE,
) -> tuple[int, int]:
    """Clamp page (>= 1) and per_page (1 .. max_per_page)."""
    p = max(1, int(page or 1))
    pp = int(per_page) if per_page is not None else default_per_page
    pp = max(1, min(pp, max_per_page))
    return p, pp


def cursor_paginate_desc(
    query,
    id_col,
    cursor: int | None = None,
    limit: int | None = 16,
    *,
    max_limit: int = MAX_PAGE_SIZE,
) -> tuple[list, int | None]:
    """Keyset/cursor pagination ordered descending by id_col.

    Returns (items, next_cursor).
    """
    _, bounded_limit = clamp_pagination(1, limit, default_per_page=16, max_per_page=max_limit)
    q = query
    if cursor is not None and cursor > 0:
        q = q.filter(id_col < cursor)
    rows = q.order_by(id_col.desc()).limit(bounded_limit + 1).all()
    has_more = len(rows) > bounded_limit
    items = rows[:bounded_limit]
    next_cursor = items[-1].id if (has_more and items) else None
    return items, next_cursor
