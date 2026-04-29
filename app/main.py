from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .settings import Settings, get_settings, save_local_env
from .wiser import (
    WiserHubAuthenticationError,
    WiserHubClient,
    WiserHubConnectionError,
    WiserHubError,
)


STATIC_DIR = Path(__file__).resolve().parent / "static"


class RoomTargetRequest(BaseModel):
    temperature: float = Field(..., ge=5, le=30)
    duration_minutes: int | None = Field(default=None, ge=5, le=24 * 60)


class RoomBoostRequest(BaseModel):
    increase_c: float = Field(default=1.0, ge=0, le=5)
    duration_minutes: int = Field(default=30, ge=5, le=24 * 60)


class HotWaterRequest(BaseModel):
    state: str = Field(..., pattern="^(on|off|On|Off)$")
    duration_minutes: int | None = Field(default=None, ge=5, le=24 * 60)


class ConfigRequest(BaseModel):
    host: str = Field(..., min_length=1, max_length=255)
    secret: str = Field(..., min_length=1, max_length=255)
    enable_control: bool = False


class Runtime:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.last_snapshot: dict[str, Any] | None = None
        self.last_error: str | None = None
        self.last_success_at: str | None = None
        self.fetch_lock = asyncio.Lock()

    def client(self) -> WiserHubClient:
        if not self.settings.configured:
            raise HTTPException(status_code=428, detail="WISER_HOST and WISER_SECRET are not configured")
        return WiserHubClient(
            self.settings.wiser_host or "",
            self.settings.wiser_secret or "",
            self.settings.request_timeout_seconds,
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    runtime = Runtime(settings)
    app.state.runtime = runtime

    poll_task = asyncio.create_task(_poll_loop(runtime))
    try:
        yield
    finally:
        poll_task.cancel()
        try:
            await poll_task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Drayton Wiser Monitor", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
async def status(refresh: bool = Query(default=False)) -> dict[str, Any]:
    runtime = _runtime()
    if runtime.settings.configured and (refresh or runtime.last_snapshot is None):
        await _fetch_and_store(runtime)
    return _status_payload(runtime)


@app.post("/api/config")
async def update_config(payload: ConfigRequest) -> dict[str, Any]:
    runtime = _runtime()
    try:
        save_local_env(payload.host, payload.secret, payload.enable_control)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    runtime.settings = get_settings()
    runtime.last_snapshot = None
    runtime.last_error = None
    runtime.last_success_at = None
    try:
        await _fetch_and_store(runtime)
    except HTTPException:
        pass
    return _status_payload(runtime)


@app.post("/api/refresh")
async def refresh() -> dict[str, Any]:
    runtime = _runtime()
    await _fetch_and_store(runtime)
    return _status_payload(runtime)


@app.get("/api/deep-dive")
async def deep_dive() -> dict[str, Any]:
    runtime = _runtime()
    try:
        return await runtime.client().get_deep_dive()
    except WiserHubAuthenticationError as exc:
        runtime.last_error = str(exc)
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except WiserHubConnectionError as exc:
        runtime.last_error = str(exc)
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except WiserHubError as exc:
        runtime.last_error = str(exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/rooms/{room_id}/target")
async def set_room_target(room_id: int, payload: RoomTargetRequest) -> dict[str, Any]:
    runtime = _runtime()
    _ensure_controls_enabled(runtime)
    await runtime.client().set_room_target(room_id, payload.temperature, payload.duration_minutes)
    await _fetch_and_store(runtime)
    return _status_payload(runtime)


@app.post("/api/rooms/{room_id}/boost")
async def boost_room(room_id: int, payload: RoomBoostRequest) -> dict[str, Any]:
    runtime = _runtime()
    _ensure_controls_enabled(runtime)
    await runtime.client().boost_room(room_id, payload.increase_c, payload.duration_minutes)
    await _fetch_and_store(runtime)
    return _status_payload(runtime)


@app.post("/api/rooms/{room_id}/cancel")
async def cancel_room(room_id: int) -> dict[str, Any]:
    runtime = _runtime()
    _ensure_controls_enabled(runtime)
    await runtime.client().cancel_room_override(room_id)
    await _fetch_and_store(runtime)
    return _status_payload(runtime)


@app.post("/api/system/cancel-overrides")
async def cancel_all_overrides() -> dict[str, Any]:
    runtime = _runtime()
    _ensure_controls_enabled(runtime)
    await runtime.client().cancel_all_overrides()
    await _fetch_and_store(runtime)
    return _status_payload(runtime)


@app.post("/api/hot-water/{hot_water_id}/override")
async def set_hot_water(hot_water_id: int, payload: HotWaterRequest) -> dict[str, Any]:
    runtime = _runtime()
    _ensure_controls_enabled(runtime)
    await runtime.client().set_hot_water(hot_water_id, payload.state, payload.duration_minutes)
    await _fetch_and_store(runtime)
    return _status_payload(runtime)


@app.post("/api/hot-water/{hot_water_id}/cancel")
async def cancel_hot_water(hot_water_id: int) -> dict[str, Any]:
    runtime = _runtime()
    _ensure_controls_enabled(runtime)
    await runtime.client().cancel_hot_water_override(hot_water_id)
    await _fetch_and_store(runtime)
    return _status_payload(runtime)


async def _poll_loop(runtime: Runtime) -> None:
    while True:
        if runtime.settings.configured:
            try:
                await _fetch_and_store(runtime)
            except Exception as exc:  # Polling should not stop the web UI.
                runtime.last_error = str(exc)
        await asyncio.sleep(runtime.settings.poll_interval_seconds)


async def _fetch_and_store(runtime: Runtime) -> dict[str, Any]:
    async with runtime.fetch_lock:
        try:
            snapshot = await runtime.client().get_snapshot()
        except WiserHubAuthenticationError as exc:
            runtime.last_error = str(exc)
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except WiserHubConnectionError as exc:
            runtime.last_error = str(exc)
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except WiserHubError as exc:
            runtime.last_error = str(exc)
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        runtime.last_snapshot = snapshot
        runtime.last_error = None
        runtime.last_success_at = snapshot["captured_at"]
        return snapshot


def _status_payload(runtime: Runtime) -> dict[str, Any]:
    return {
        "configured": runtime.settings.configured,
        "wiser_host": runtime.settings.wiser_host,
        "controls_enabled": runtime.settings.enable_control,
        "poll_interval_seconds": runtime.settings.poll_interval_seconds,
        "last_error": runtime.last_error,
        "last_success_at": runtime.last_success_at,
        "snapshot": runtime.last_snapshot,
    }


def _ensure_controls_enabled(runtime: Runtime) -> None:
    if not runtime.settings.configured:
        raise HTTPException(status_code=428, detail="WISER_HOST and WISER_SECRET are not configured")
    if not runtime.settings.enable_control:
        raise HTTPException(status_code=403, detail="Set WISER_ENABLE_CONTROL=true to enable heating controls")


def _runtime() -> Runtime:
    return app.state.runtime
