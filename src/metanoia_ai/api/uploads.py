"""Multipart file schemas compatible with Swagger's native file pickers."""

from typing import Annotated

from fastapi import UploadFile
from pydantic import BeforeValidator, WithJsonSchema

FILE_SCHEMA = {"type": "string", "format": "binary"}
FILES_SCHEMA = {"type": "array", "items": FILE_SCHEMA}


def omit_empty_uploads(value: object) -> object:
    """An unselected optional picker may submit empty multipart text parts."""
    if isinstance(value, list):
        remaining = [item for item in value if not isinstance(item, str) or item != ""]
        return remaining or None
    return value


OptionalUploads = Annotated[
    list[UploadFile] | None,
    BeforeValidator(omit_empty_uploads),
    WithJsonSchema(FILES_SCHEMA),
]
RequiredUploads = Annotated[list[UploadFile], WithJsonSchema(FILES_SCHEMA)]
