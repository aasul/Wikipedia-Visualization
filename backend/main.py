import asyncio
from contextlib import asynccontextmanager
from os import environ
from typing import Annotated

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
import httpx

from search import shortest_path
from wiki import Wikipedia


@asynccontextmanager
async def lifespan(app):
    user_agent = environ.get(
        "WIKI_USER_AGENT",
        "WikipediaPathVisualizer/0.1 (https://github.com/Teen-Rustaceans/Wikipedia-Visualization)",
    )
    concurrency = min(5, max(1, int(environ.get("WIKI_CONCURRENCY", "3"))))
    async with httpx.AsyncClient(
        headers={"User-Agent": user_agent},
        timeout=15.0,
        limits=httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency),
    ) as client:
        app.state.wiki = Wikipedia(client, concurrency)
        app.state.timeout = max(0.001, float(environ.get("WIKI_TIMEOUT_SECONDS", "45")))
        app.state.max_articles = max(2, int(environ.get("WIKI_MAX_ARTICLES", "30000")))
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
Article = Annotated[str, Query(min_length=1, max_length=255)]


@app.get("/path")
async def path(request: Request, start: Article, target: Article):
    state = request.app.state

    async def wait_for_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    async with asyncio.TaskGroup() as group:
        search = group.create_task(shortest_path(state.wiki, start, target, state.timeout, state.max_articles))
        disconnect = group.create_task(wait_for_disconnect())
        await asyncio.wait((search, disconnect), return_when=asyncio.FIRST_COMPLETED)
        if disconnect.done():
            search.cancel()
            return Response(status_code=499)
        disconnect.cancel()

    result = search.result()
    code = {"invalid_article": 404, "upstream_error": 502}.get(result["status"], 200)
    return JSONResponse(result, status_code=code)
