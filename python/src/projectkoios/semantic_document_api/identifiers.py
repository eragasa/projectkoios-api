"""Bounded path-free identities for the HTTP boundary."""

from __future__ import annotations

import re

MAX_DOCUMENT_ID_LENGTH = 256
_DOCUMENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")


def validate_document_id(value: str) -> str:
    """Return one bounded path-free document identity."""

    if (
        type(value) is not str
        or _DOCUMENT_ID.fullmatch(value) is None
        or ".." in value
        or (len(value) >= 2 and value[0].isalpha() and value[1] == ":")
    ):
        raise ValueError("document identity is invalid")
    return value
