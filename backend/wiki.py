import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import monotonic

import httpx

from search import InvalidArticle, WikiUnavailable


API_URL = "https://en.wikipedia.org/w/api.php"
CACHE_TTL = 600
CACHE_SIZE = 2048


class Wikipedia:
    def __init__(self, client, concurrency):
        self.client = client
        self.concurrency = concurrency
        self.slots = asyncio.Semaphore(concurrency)
        self.next_request = 0.0
        self.cache = {}

    def cached_query(self, key):
        cached = self.cache.get(key)
        if cached is not None:
            if monotonic() - cached[0] < CACHE_TTL:
                return cached[1]
            del self.cache[key]

    async def query(self, read, **params):
        key = tuple(sorted(params.items()))
        cached = self.cached_query(key)
        if cached is not None:
            return cached

        for attempt in range(3):
            async with self.slots:
                # Space new requests across searches and honor a shared retry cooldown.
                while (delay := self.next_request - monotonic()) > 0:
                    await asyncio.sleep(delay)
                cached = self.cached_query(key)
                if cached is not None:
                    return cached
                self.next_request = monotonic() + 0.15
                try:
                    response = await self.client.get(
                        API_URL,
                        params={"action": "query", "format": "json", "formatversion": 2, "maxlag": 5, **params},
                    )
                except httpx.TimeoutException as exc:
                    raise WikiUnavailable("A request to the Wikipedia API timed out.") from exc
                except httpx.RequestError as exc:
                    raise WikiUnavailable("Could not reach the Wikipedia API.") from exc

                payload = {}
                if response.is_success:
                    try:
                        payload = response.json()
                    except ValueError as exc:
                        raise WikiUnavailable("Wikipedia returned an unreadable response.") from exc

                error = None
                if isinstance(payload, dict) and "error" in payload:
                    details = payload["error"]
                    error = details.get("code") if isinstance(details, dict) else None
                    if not isinstance(error, str) or not error:
                        raise WikiUnavailable("Wikipedia returned an unrecognized API error.")
                if response.status_code in (429, 503) or error in {"ratelimited", "maxlag", "readonly"}:
                    retry_in = retry_delay(response.headers.get("Retry-After"), 2 ** attempt)
                    self.next_request = max(self.next_request, monotonic() + retry_in)
                    continue
                if not response.is_success or error:
                    raise WikiUnavailable(f"Wikipedia API request failed ({error or response.status_code}).")

                try:
                    result = read(payload)
                except (AttributeError, KeyError, TypeError, ValueError) as exc:
                    raise WikiUnavailable("Wikipedia returned an incomplete or unexpected response.") from exc
                if len(self.cache) >= CACHE_SIZE and key not in self.cache:
                    del self.cache[next(iter(self.cache))]
                self.cache[key] = (monotonic(), result)
                return result

        raise WikiUnavailable("Wikipedia is rate-limiting requests or temporarily unavailable.")

    async def resolve(self, start, target):
        titles = [title.replace("_", " ").split("#", 1)[0].strip() for title in (start, target)]
        for title in titles:
            if not title or "|" in title:
                raise InvalidArticle("Enter a single Wikipedia article title in each field.")

        aliases, pages = await self.query(
            read_resolved_titles, titles="|".join(dict.fromkeys(titles)), redirects=1,
        )
        resolved = []
        for title in titles:
            canonical = title
            seen = set()
            while canonical in aliases and canonical not in seen:
                seen.add(canonical)
                canonical = aliases[canonical]
            if canonical not in pages:
                raise InvalidArticle(f'No English Wikipedia article found for "{title}".')
            resolved.append(canonical)
        return resolved

    async def links(self, title, incoming, continuation):
        if incoming:
            params = {"list": "backlinks", "bltitle": title, "blnamespace": 0, "bllimit": "max"}
            cursor_key = "blcontinue"
        else:
            params = {"prop": "links", "titles": title, "plnamespace": 0, "pllimit": "max"}
            cursor_key = "plcontinue"

        def read_links(response):
            query = response["query"]
            if incoming:
                links = query["backlinks"]
            else:
                page, = query["pages"]
                if page["title"] != title:
                    raise ValueError("Unexpected source title")
                links = page.get("links", [])
            cursor = response.get("continue", {})
            if not isinstance(cursor, dict) or not isinstance(links, list):
                raise ValueError("Invalid link page")
            if cursor and (
                set(cursor) != {"continue", cursor_key}
                or not all(isinstance(value, str) and value for value in cursor.values())
                or cursor == continuation
            ):
                raise ValueError("Invalid continuation")
            titles = [link["title"] for link in links]
            if not all(isinstance(title, str) and title for title in titles):
                raise ValueError("Invalid linked title")
            return titles, cursor

        return await self.query(read_links, **params, **continuation)


def read_resolved_titles(response):
    query = response["query"]
    if "pages" not in query and not (query.get("redirects") or query.get("interwiki")):
        raise ValueError("Missing title resolution")
    if not isinstance(query.get("pages", []), list):
        raise ValueError("Invalid title resolution")
    # API normalization may change capitalization, whitespace and Unicode before redirecting.
    aliases = {
        item["from"]: item["to"]
        for item in (*query.get("normalized", []), *query.get("redirects", []))
    }
    pages = {
        page["title"] for page in query.get("pages", [])
        if page["ns"] == 0 and not any(flag in page for flag in ("missing", "invalid", "redirect"))
    }
    if not all(isinstance(title, str) and title for title in (*aliases, *aliases.values(), *pages)):
        raise ValueError("Invalid resolved title")
    return aliases, pages


def retry_delay(value, fallback):
    if value is not None:
        try:
            return max(fallback, int(value))
        except ValueError:
            try:
                return max(fallback, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return fallback
