import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from starlette.requests import Request

from main import path
from search import shortest_path
from wiki import Wikipedia


class Graph:
    concurrency = 1

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    async def resolve(self, start, target):
        return start, target

    async def links(self, title, incoming, continuation):
        page = continuation.get("page", 0)
        self.calls.append((title, incoming, page))
        pages = self.pages.get((title, incoming), [[]])
        cursor = {"page": page + 1} if page + 1 < len(pages) else {}
        return pages[page], cursor


class SearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_finishes_paginated_layer_before_expanding_next_depth(self):
        wiki = Graph({
            ("Start", False): [["A", "B"]],
            ("Target", True): [["X", "Y"], ["Z"]],
            ("A", False): [["C"], ["Z"]],
            ("C", False): [["X"]],
        })
        result = await shortest_path(wiki, "Start", "Target", 1, 100)

        self.assertEqual(result["path"], ["Start", "A", "Z", "Target"])
        self.assertEqual(wiki.calls, [
            ("Start", False, 0), ("Target", True, 0), ("Target", True, 1),
            ("A", False, 0), ("B", False, 0), ("A", False, 1),
        ])
        self.assertIn(("Z", "Target"), result["graph"]["edges"])

    async def test_limit_allows_proven_path_on_later_page(self):
        wiki = Graph({("Start", False): [["Extra"], ["Target"]]})
        result = await shortest_path(wiki, "Start", "Target", 1, 2)

        self.assertEqual(result["path"], ["Start", "Target"])
        self.assertEqual(result["graph"]["nodes"], ["Start", "Target"])

    async def test_limit_and_completed_search_have_different_statuses(self):
        capped = Graph({("Start", False): [["Extra"], []]})
        empty = Graph({})

        for wiki, expected in ((capped, "exploration_limit"), (empty, "no_path")):
            with self.subTest(status=expected):
                result = await shortest_path(wiki, "Start", "Target", 1, 2)
                self.assertEqual(result["status"], expected)
                self.assertIsNone(result["path"])
                self.assertIsNone(result["transitions"])

    async def test_graph_cap_preserves_path_edges(self):
        wiki = Graph({
            ("Start", False): [["A", "B"]],
            ("Target", True): [["B"]],
        })
        with patch("search.MAX_GRAPH_EDGES", 1):
            result = await shortest_path(wiki, "Start", "Target", 1, 100)

        self.assertTrue(result["graph"]["edges_truncated"])
        self.assertEqual(result["graph"]["edges"], [("Start", "A"), ("Start", "B"), ("B", "Target")])


class EndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_cancels_inflight_upstream_requests(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def upstream(request):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def receive():
            await started.wait()
            return {"type": "http.disconnect"}

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            state = SimpleNamespace(wiki=Wikipedia(client, 1), timeout=10, max_articles=100)
            request = Request({"type": "http", "app": SimpleNamespace(state=state)}, receive)
            response = await asyncio.wait_for(path(request, "Start", "Target"), 1)

        self.assertEqual(response.status_code, 499)
        self.assertTrue(cancelled.is_set())

    async def test_timeout_during_link_fetch_leaves_no_path(self):
        started = asyncio.Event()

        async def upstream(request):
            if request.url.params.get("redirects"):
                return resolved()
            started.set()
            await asyncio.Future()

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            wiki = Wikipedia(client, 1)
            result = await shortest_path(wiki, "Start", "Target", 0.3, 100)

        self.assertTrue(started.is_set())
        self.assertEqual(result["status"], "timeout")
        self.assertIsNone(result["path"])
        self.assertIsNone(result["transitions"])


def resolved():
    return httpx.Response(200, json={
        "query": {"pages": [{"ns": 0, "title": title} for title in ("Start", "Target")]},
    })


class WikipediaTests(unittest.IsolatedAsyncioTestCase):
    async def test_normalizes_and_follows_endpoint_redirects_before_self_search(self):
        def upstream(request):
            self.assertEqual(request.url.params["titles"], "old title|New title")
            self.assertEqual(request.url.params["redirects"], "1")
            return httpx.Response(200, json={"query": {
                "normalized": [{"from": "old title", "to": "Old title"}],
                "redirects": [{"from": "Old title", "to": "Alias"}, {"from": "Alias", "to": "New title"}],
                "pages": [{"ns": 0, "title": "New title"}],
            }})

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            result = await shortest_path(Wikipedia(client, 1), " old_title#section ", "New title", 1, 100)

        self.assertEqual(result["path"], ["New title"])
        self.assertEqual(result["transitions"], 0)

    async def test_missing_endpoint_is_invalid_but_missing_link_page_is_empty(self):
        def upstream(request):
            return httpx.Response(200, json={"query": {"pages": [
                {"ns": 0, "title": "Missing", "missing": True},
            ]}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            wiki = Wikipedia(client, 1)
            result = await shortest_path(wiki, "Missing", "Target", 1, 100)
            self.assertEqual(result["status"], "invalid_article")
            self.assertEqual(await wiki.links("Missing", False, {}), ([], {}))

    async def test_malformed_neighbor_response_is_upstream_error_and_is_not_cached(self):
        for malformed in ({"query": {}}, {"query": {"pages": [{"title": "Start", "links": None}]}},
                          {"query": {"pages": [{"title": "Start"}]}, "continue": {"continue": "||"}}):
            with self.subTest(payload=malformed):
                requests = []

                def upstream(request):
                    requests.append(dict(request.url.params))
                    if request.url.params.get("redirects"):
                        return resolved()
                    if len(requests) == 2:
                        return httpx.Response(200, json=malformed)
                    return httpx.Response(200, json={"query": {"pages": [
                        {"title": "Start", "links": [{"title": "Target"}]},
                    ]}})

                async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
                    wiki = Wikipedia(client, 1)
                    first = await shortest_path(wiki, "Start", "Target", 1, 100)
                    second = await shortest_path(wiki, "Start", "Target", 1, 100)
                    third = await shortest_path(wiki, "Start", "Target", 1, 100)

                self.assertEqual(first["status"], "upstream_error")
                self.assertIsNone(first["path"])
                self.assertEqual(second["path"], ["Start", "Target"])
                self.assertEqual(third["path"], second["path"])
                self.assertEqual(len(requests), 3)
                self.assertEqual(requests[-1]["prop"], "links")
                self.assertEqual(requests[-1]["plnamespace"], "0")
                self.assertNotIn("redirects", requests[-1])

    async def test_retry_cooldown_spaces_requests_and_caches_success(self):
        requests = []

        def upstream(request):
            requests.append(dict(request.url.params))
            if len(requests) == 1:
                return httpx.Response(429, headers={"Retry-After": "2"})
            return httpx.Response(200, json={"query": {"backlinks": [{"title": "Start"}]}})

        now = 10.0

        async def advance(delay):
            nonlocal now
            now += delay

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            with patch("wiki.monotonic", lambda: now), patch("wiki.asyncio.sleep", advance):
                wiki = Wikipedia(client, 1)
                self.assertEqual(await wiki.links("Target", True, {}), (["Start"], {}))
                self.assertEqual(now, 12.0)
                self.assertEqual(await wiki.links("Target", True, {}), (["Start"], {}))
                self.assertEqual(len(requests), 2)
                self.assertEqual(requests[-1]["list"], "backlinks")
                self.assertEqual(requests[-1]["blnamespace"], "0")
                self.assertNotIn("blredirect", requests[-1])
