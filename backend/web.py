from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class UIStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if path == "manifest.webmanifest" and isinstance(response, FileResponse):
            response.headers["content-type"] = "application/manifest+json"
        return response


def is_ui_path(path: str) -> bool:
    return path == "/ui" or path.startswith("/ui/")


class NoStoreMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or is_ui_path(scope["path"]):
            await self.app(scope, receive, send)
            return

        async def send_no_store(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                policies = ",".join(headers.getlist("cache-control"))
                if not any(policy.strip().lower() == "no-store" for policy in policies.split(",")):
                    headers["cache-control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_no_store)


def mount_ui(app: FastAPI, directory: Path | None = None):
    directory = directory or Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if (directory / "index.html").is_file():
        app.mount("/ui", UIStaticFiles(directory=directory, html=True), name="ui")

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/ui/")
