"""FastAPI application entrypoint."""

from fastapi import FastAPI

from app import __version__

app = FastAPI(title="Kestrel", version=__version__)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness probe: the process is up. Never touches upstream."""
    return {"status": "ok"}
