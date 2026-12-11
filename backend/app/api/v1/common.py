from typing import Annotated, NoReturn

from fastapi import HTTPException, Query

Cursor = Annotated[str | None, Query(max_length=512)]
Limit = Annotated[int, Query(ge=1, le=100)]


def todo() -> NoReturn:
    """Contract is defined; behaviour arrives in a later phase."""
    raise HTTPException(501, "Not implemented yet")
