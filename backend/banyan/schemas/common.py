from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class Model(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Page(Model, Generic[T]):
    """A page of a list endpoint: ``limit`` / ``offset`` in, ``items`` and ``total`` out (docs/09 §1)."""

    items: list[T]
    total: int
