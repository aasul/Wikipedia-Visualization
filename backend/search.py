import asyncio
from collections import deque
from time import monotonic


MAX_GRAPH_EDGES = 5_000


class InvalidArticle(Exception):
    pass


class WikiUnavailable(Exception):
    pass


async def shortest_path(wiki, start, target, timeout, max_articles):
    began = monotonic()
    nodes = {}
    edges = {}
    edges_truncated = False
    path = None

    def result(status, message=None):
        if path:
            edges.update(dict.fromkeys(zip(path, path[1:])))
        return {
            "status": status,
            "message": message,
            "path": path,
            "transitions": len(path) - 1 if path is not None else None,
            "explored_articles": len(nodes),
            "duration_ms": round((monotonic() - began) * 1000),
            "graph": {"nodes": list(nodes), "edges": list(edges), "edges_truncated": edges_truncated},
        }

    try:
        async with asyncio.timeout(timeout):
            start, target = await wiki.resolve(start, target)
            nodes.update(dict.fromkeys((start, target)))
            if start == target:
                path = [start]
                return result("found")

            # The forward parent points toward start, the backward parent toward target.
            parents = [{start: None}, {target: None}]
            frontiers = [[start], [target]]
            while all(frontiers):
                side = int(len(frontiers[1]) < len(frontiers[0]))
                own, other = parents[side], parents[1 - side]
                pending = deque((title, {}) for title in frontiers[side])
                next_frontier = []
                hit_limit = False

                while pending:
                    # Cache hits may complete without yielding to the timeout.
                    await asyncio.sleep(0)
                    batch = [pending.popleft() for _ in range(min(len(pending), wiki.concurrency))]
                    async with asyncio.TaskGroup() as group:
                        tasks = [
                            group.create_task(wiki.links(title, incoming=bool(side), continuation=cursor))
                            for title, cursor in batch
                        ]
                    for (title, _), task in zip(batch, tasks):
                        links, cursor = task.result()
                        if cursor:
                            pending.append((title, cursor))
                        for neighbor in links:
                            if neighbor not in nodes:
                                if len(nodes) >= max_articles:
                                    hit_limit = True
                                    continue
                                nodes[neighbor] = None

                            edge = (neighbor, title) if side else (title, neighbor)
                            if len(edges) < MAX_GRAPH_EDGES:
                                edges[edge] = None
                            elif edge not in edges:
                                edges_truncated = True
                            if neighbor in own:
                                continue
                            own[neighbor] = title
                            next_frontier.append(neighbor)
                            if neighbor in other:
                                # Before this layer the two full search balls were disjoint.
                                # This intersection adds exactly one to their combined radii,
                                # attaining the lower bound for any possible path.
                                path = reconstruct(neighbor, *parents)
                                return result("found")

                # A later page can still intersect the opposite ball using known titles.
                if hit_limit:
                    return result("exploration_limit", f"Reached the {max_articles:,}-article limit.")
                frontiers[side] = next_frontier

            return result("no_path", "No directed path exists between these articles.")
    except TimeoutError:
        return result("timeout", "The search timed out before it established a shortest path.")
    except InvalidArticle as exc:
        return result("invalid_article", str(exc))
    except WikiUnavailable as exc:
        return result("upstream_error", str(exc))
    except ExceptionGroup as exc:
        unavailable, other = exc.split(WikiUnavailable)
        if other is not None:
            raise other
        return result("upstream_error", str(unavailable.exceptions[0]))


def reconstruct(meeting, forward, backward):
    prefix = []
    article = meeting
    while article is not None:
        prefix.append(article)
        article = forward[article]

    path = prefix[::-1]
    article = backward[meeting]
    while article is not None:
        path.append(article)
        article = backward[article]
    return path
