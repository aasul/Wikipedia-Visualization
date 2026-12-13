# wikipedia shortest path
finds the shortest hyperlink path between two wikipedia stuffs.

uses bidirectional bfs and the wikipedia api.
resolves redirects at the endpoints for free. inside the graph, each direct api-reported link is one hop.
requires python 3.11+, bash 4.3+, and node ^20.19.0 or >=22.12.0.
`python3 -m venv backend/.venv && backend/.venv/bin/python -m pip install -r backend/requirements.txt`
`npm --prefix frontend ci`
run *./start.sh* and open http://127.0.0.1:5173
with the app running, use `backend/.venv/bin/python backend/live_check.py` to check paths against wikipedia.
