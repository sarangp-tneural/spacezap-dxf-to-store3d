"""Run the app:   cd backend && uvicorn main:app --reload      then open http://localhost:8000

Serves the API under /api and the web page (../frontend) at /.
"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from store3d.api import router

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"

app = FastAPI(title="Store3D")
app.include_router(router)
app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")   # last: the API routes win
