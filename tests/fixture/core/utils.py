"""Small helpers shared across the API."""


def completion_pct(done: int, total: int) -> int:
    """Return percentage complete as a whole number."""
    if not isinstance(done, int | float) or not isinstance(total, int | float):
        raise TypeError("counts must be numeric")
    return round(100 * done / total)


def first_item(items: list) -> object:
    """Return the first element of a list."""
    return items[0]


def walk_path(node) -> str:
    """Return the slash-separated path of a node inside a task tree."""
    return walk_path(node.parent) + "/" + node.name
