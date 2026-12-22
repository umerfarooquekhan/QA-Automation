"""api/main.py - FastAPI app.

    uvicorn api.main:app --reload --port 8000
"""
from __future__ import annotations

import subprocess
import sys
from contextlib import asynccontextmanager
from typing import Any, Callable, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routes import assistant, auth, cases, control, executions, live, overview, runs, sites
from api.services.run_store import ApiStore
from api.settings import ApiSettings, load_api_settings
from core import netguard


async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI's default handler echoes the submitted input back - that would include the password.
    errors = [{"loc": list(e.get("loc", [])), "msg": str(e.get("msg", "")).removeprefix("Value error, "), "type": e.get("type", "")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


def create_app(*, store: Optional[ApiStore] = None, settings: Optional[ApiSettings] = None,
               assistant_model: Optional[Callable[[], Any]] = None,
               mailer: Optional[Callable[[str, str, str], None]] = None) -> FastAPI:
    settings = settings or load_api_settings()
    netguard.activate()        # this is the service: user-given URLs must not point into our own network

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings
        app.state.store = store or ApiStore(workspace_id=settings.workspace_id)
        app.state.assistant_model = assistant_model     # tests plug in a scripted model
        app.state.mailer = mailer                       # tests plug in a fake; None = SMTP from .env
        app.state.store.ensure_indexes()
        from api.services.auth import Accounts
        from api.services.credits import Credits
        Accounts(app.state.store.db).ensure_indexes()
        Credits.ensure_indexes(app.state.store.db)
        from api.services import ratelimit
        ratelimit.ensure_indexes(app.state.store.db)
        from api.services import sites as site_service
        site_service.ensure_indexes(app.state.store.db)
        worker = None
        if settings.embedded_worker and store is None:
            # dev convenience: one command starts API + worker. With --reload every code change restarts it,
            # which stops a running crawl - use a separate `python -m api.worker` for long runs.
            worker = subprocess.Popen([sys.executable, "-m", "api.worker"])
        yield
        if worker is not None:
            worker.terminate()
        if store is None:
            app.state.store.close()

    app = FastAPI(title="Proofrun API", version="1.0.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"],
                       allow_credentials=True)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.include_router(auth.router)
    app.include_router(runs.router)
    app.include_router(control.router)
    app.include_router(live.router)
    app.include_router(executions.router)
    app.include_router(cases.router)
    app.include_router(overview.router)
    app.include_router(assistant.router)
    app.include_router(sites.router)
    return app


app = create_app()
