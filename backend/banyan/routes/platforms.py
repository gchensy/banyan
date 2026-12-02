"""The platform capability registry, read-only (docs/09 §2; MCP `get_platform_capabilities`)."""

from fastapi import APIRouter

from ..deps import Reader
from ..platforms.registry import PLATFORMS
from ..schemas.platforms import PlatformOut

router = APIRouter(prefix="/platforms", tags=["platforms"])


@router.get("", response_model=list[PlatformOut])
def list_platforms(actor: Reader) -> list[PlatformOut]:
    return [PlatformOut.of(p) for p in PLATFORMS.values()]
