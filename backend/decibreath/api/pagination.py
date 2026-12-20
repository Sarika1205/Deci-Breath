"""Keyset pagination that leaves response bodies alone.

Lists stay plain JSON arrays (the web app depends on that). A caller that wants pages passes
`limit` and then the opaque `cursor` from the previous response's `X-Next-Cursor` header; the
header is absent on the last page.
"""

import base64
import binascii
import json
from typing import Annotated, Any

from fastapi import HTTPException, Query, Response, status

NEXT_CURSOR_HEADER = "X-Next-Cursor"

Limit = Annotated[int | None, Query(ge=1, le=100, description="Page size (keyset pagination).")]
Cursor = Annotated[
    str | None,
    Query(max_length=200, description="Opaque cursor from the previous X-Next-Cursor header."),
]


def encode_cursor(values: list[Any]) -> str:
    raw = json.dumps(values, default=str, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str, n: int) -> list[Any]:
    """The `n` key values stored in a cursor; 400 if it was not made by `encode_cursor`."""
    try:
        values = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid cursor.") from exc
    if not isinstance(values, list) or len(values) != n:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid cursor.")
    return values


def page[T](rows: list[T], size: int, response: Response, key: Any) -> list[T]:
    """Trim a `size + 1` fetch to `size` and set X-Next-Cursor from the last kept row's key."""
    if len(rows) > size:
        rows = rows[:size]
        response.headers[NEXT_CURSOR_HEADER] = encode_cursor(key(rows[-1]))
    return rows
