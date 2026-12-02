from fastapi import APIRouter, Depends
from pydantic import BaseModel

from .. import __version__
from ..db.base import Database
from ..deps import get_database

router = APIRouter(tags=["system"])


class HealthOut(BaseModel):
    status: str
    version: str
    database: str


@router.get("/health", response_model=HealthOut)
def health(db: Database = Depends(get_database)) -> HealthOut:
    """Liveness, version and dialect. Public: the container health check and the desktop shell poll it."""
    return HealthOut(status="ok", version=__version__, database=db.dialect)
