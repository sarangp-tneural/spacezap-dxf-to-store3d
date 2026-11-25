"""Add the Store3D API to a FastAPI app you already have.

    pip install "./backend[server]"
    uvicorn examples.mount_in_fastapi:app --reload        # run from the repo root
    POST http://localhost:8000/store3d/api/scene   (multipart: file=@plan.dxf)

To also serve the web page, point StaticFiles at the frontend folder (see below).
"""
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from store3d import Config, create_router

app = FastAPI(title="My app")

@app.get("/hello")                              # ...your own routes...
def hello():
    return {"hello": "world"}

# The Store3D router, under a prefix of your choice. Pass a Config to be explicit; with none it reads .env.
config = Config.from_env().with_(max_upload_mb=10)
store3d = FastAPI()
store3d.include_router(create_router(config))
if config.frontend_dir:                         # optional: the upload page + 3D viewer (mounted last, so the API wins)
    store3d.mount("/", StaticFiles(directory=config.frontend_dir, html=True), name="web")
app.mount("/store3d", store3d)
