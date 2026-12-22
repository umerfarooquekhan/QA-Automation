"""api/routes/sites.py - confirm that a site belongs to the workspace before the agent may test it.

GET  /api/sites/check?url=   does this site need confirming, is it confirmed, and the code to put on it
POST /api/sites/verify {url} look for the code on the site now
"""
from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from api.deps import get_settings, get_store
from api.services import ratelimit, sites
from api.services.run_store import ApiStore
from api.settings import ApiSettings

router = APIRouter(prefix="/api/sites", tags=["sites"])


class SiteCheck(BaseModel):
    host: str
    required: bool                 # this server asks for confirmation at all
    demo: bool                     # a public practice site: no confirmation needed
    verified: bool                 # may be explored now
    code: Optional[str] = None     # what to put on the site (only while it is not confirmed)
    file_url: Optional[str] = None
    meta_tag: Optional[str] = None


class VerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=8, max_length=2000)


def site_status(store: ApiStore, settings: ApiSettings, url: str) -> SiteCheck:
    parts = urlsplit((url or "").strip())
    host = sites.site_host(url)
    if parts.scheme not in ("http", "https") or not host:
        raise HTTPException(status_code=422, detail="Enter the full address of the site, starting with https://")
    demo = sites.is_demo(host, settings.demo_hosts)
    if not settings.site_verification:
        return SiteCheck(host=host, required=False, demo=demo, verified=True)
    if demo or sites.is_verified(store.db, store.workspace_id, host):
        return SiteCheck(host=host, required=True, demo=demo, verified=True)
    code = sites.site_code(settings.secret_key, store.workspace_id, host)
    return SiteCheck(host=host, required=True, demo=False, verified=False, code=code,
                     file_url=f"{parts.scheme}://{parts.netloc}{sites.WELL_KNOWN}",
                     meta_tag=f'<meta name="{sites.META_NAME}" content="{code}">')


@router.get("/check", response_model=SiteCheck)
def check(url: str = Query(min_length=8, max_length=2000), store: ApiStore = Depends(get_store),
          settings: ApiSettings = Depends(get_settings)) -> SiteCheck:
    return site_status(store, settings, url)


@router.post("/verify", response_model=SiteCheck)
def verify(body: VerifyIn, store: ApiStore = Depends(get_store),
           settings: ApiSettings = Depends(get_settings)) -> SiteCheck:
    status = site_status(store, settings, body.url)
    if status.verified:
        return status
    if not ratelimit.take(store.db, f"site-verify:{store.workspace_id}", 30, 3600):
        raise HTTPException(status_code=429, detail="Too many checks in the last hour. Try again a little later.")
    method = sites.check_ownership(body.url.strip(), status.code or "")
    if not method:
        raise HTTPException(status_code=422, detail=(
            f"We could not find the code on {status.host} yet. Check that the file or the tag is live "
            "(open the file address in your browser), then try again."))
    sites.mark_verified(store.db, store.workspace_id, status.host, method)
    return site_status(store, settings, body.url)
