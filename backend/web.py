from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles


def mount_ui(app: FastAPI, directory: Path | None = None):
    directory = directory or Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if (directory / "index.html").is_file():
        app.mount("/ui", StaticFiles(directory=directory, html=True), name="ui")

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/ui/")
