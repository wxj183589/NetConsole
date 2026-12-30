"""Read-only C00 repository inspection for isolated TEST runs."""

from __future__ import annotations

import os

from fastapi import FastAPI

from netconsole.backend.api.v2_product_repository_router import router
from netconsole.core.paths import PathResolver
from netconsole.core.runtime_environment import reject_legacy_desktop_on_v2_root, runtime_mode
from netconsole.core.runtime_mode import RuntimeMode
from netconsole.services.v2_product_repository import product_reader_from_environment


def create_isolated_v2_app() -> FastAPI:
    """Expose the pinned Shadow reader through a loopback-only TEST tool."""
    if not os.environ.get("NETCONSOLE_V2_REPOSITORY_ROOT") or not os.environ.get("NETCONSOLE_V2_SITE_UUID"):
        raise ValueError("V2 product factory requires pinned repository and site")
    if runtime_mode() is not RuntimeMode.TEST:
        raise ValueError("V2 repository requires an explicit isolated TEST configuration")

    paths = PathResolver()
    reject_legacy_desktop_on_v2_root(paths.data_root)
    reader = product_reader_from_environment(RuntimeMode.TEST, paths)
    if reader is None:
        raise ValueError("V2 product factory requires pinned repository and site")

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.state.v2_repository_reader = reader
    app.include_router(router, prefix="/api")
    return app
