"""SQL query safety helpers: allowlisted sorting and filtering."""


def allowlisted_sort(sort_key: str | None, allowed_map: dict, default_key: str):
    """Return an allowlisted SQLAlchemy order_by expression, never interpolating user input."""
    key = (sort_key or '').strip().lower()
    if key in allowed_map:
        return allowed_map[key]
    return allowed_map[default_key]
