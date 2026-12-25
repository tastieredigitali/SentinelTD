"""Barra delle attivita' (2.62.0): cosa sta facendo Sentinel adesso e a che punto e'."""
import re

from fastapi import APIRouter, Depends, HTTPException

from .. import activity
from ..auth import require_auth

router = APIRouter(prefix="/api/activities", tags=["activities"], dependencies=[Depends(require_auth)])


def _job(job: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{12}", job or ""):
        raise HTTPException(404)
    return job


@router.get("")
async def list_activities():
    async with activity.pool() as r:
        return {"items": await activity.listing(r)}


@router.get("/{job}")
async def get_activity(job: str):
    async with activity.pool() as r:
        st = await activity.status(r, _job(job))
    if st is None:
        raise HTTPException(404, "Attività non trovata o scaduta")
    return st


@router.delete("/{job}")
async def dismiss_activity(job: str):
    """Toglie l'attivita' dalla barra: se sta ancora lavorando, continua."""
    async with activity.pool() as r:
        await activity.dismiss(r, _job(job))
    return {"ok": True}
