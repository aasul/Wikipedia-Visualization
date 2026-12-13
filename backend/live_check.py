"""Check a running prototype using live Wikimedia hyperlink data."""

import argparse
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_URL = "https://en.wikipedia.org/w/api.php"
USER_AGENT = os.environ.get(
    "WIKI_USER_AGENT",
    "WikipediaPathVisualizer/0.1 (https://github.com/Teen-Rustaceans/Wikipedia-Visualization)",
)


def request_json(url, **params):
    request = Request(f"{url}?{urlencode(params)}", headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=90) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        return exc.code, json.load(exc)


def verify_hop(source, destination):
    code, payload = request_json(
        API_URL,
        action="query",
        format="json",
        formatversion=2,
        prop="links",
        titles=source,
        pltitles=destination,
        plnamespace=0,
    )
    pages = payload.get("query", {}).get("pages", [])
    links = {link["title"] for page in pages for link in page.get("links", [])}
    assert code == 200 and destination in links, f"Unverified directed link: {source} → {destination}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--expect-timeout", action="store_true")
    args = parser.parse_args()
    endpoint = args.base_url.rstrip("/") + "/path"

    if args.expect_timeout:
        code, result = request_json(endpoint, start="Harambe", target="Barack Obama")
        assert code == 200 and result["status"] == "timeout", result
        assert result["path"] is None and result["transitions"] is None, result
        print("Search timeout: incomplete")
        return

    cases = (
        ("Harambe", "Barack Obama"),
        ("Bread", "Barack_Obama"),
        ("Python (programming language)", "Computer science"),
        ("Bread", "Bread"),
    )
    for start, target in cases:
        code, result = request_json(endpoint, start=start, target=target)
        assert code == 200 and result["status"] == "found", {k: v for k, v in result.items() if k != "graph"}
        path = result["path"]
        assert path and result["transitions"] == len(path) - 1, path
        assert result["explored_articles"] == len(result["graph"]["nodes"])
        assert path[-1] == target.replace("_", " "), path
        if start == target:
            assert path == [start], path
        edges = {tuple(edge) for edge in result["graph"]["edges"]}
        for source, destination in zip(path, path[1:]):
            assert (source, destination) in edges
            verify_hop(source, destination)
        print(f'{start} → {target}: {" → ".join(path)} ({result["transitions"]} transitions, '
              f'{result["explored_articles"]} explored, {result["duration_ms"]} ms)')

    code, result = request_json(
        endpoint, start="Wikipedia path prototype nonexistent zzz987", target="Bread"
    )
    assert code == 404 and result["status"] == "invalid_article", result
    print("Invalid article: HTTP 404")


if __name__ == "__main__":
    main()
