"""Use Graphify's offline Canvas renderer instead of loading a CDN script."""
import json
import sys
from collections import defaultdict
from pathlib import Path

import networkx as nx
from graphify.exporters.html_large import to_large_html


def render(revision, version):
    data = json.loads(Path("graph.json").read_bytes())
    if data["graph"]["graphify_version"] != version:
        raise SystemExit("Graphify version changed. Rerun refresh.py --setup.")
    # Graphify clusters undirected links but records caller → callee in source/target.
    # NetworkX may reverse these when iterating an undirected graph for the viewer.
    graph = nx.node_link_graph({**data, "directed": True}, edges="links")
    communities = defaultdict(list)
    labels = {}
    for node, info in graph.nodes(data=True):
        group = info["community"]
        communities[group].append(node)
        labels[group] = info["community_name"]
    title = f"Dibble · {revision[:12]}"
    to_large_html(graph, communities, "graph.html", community_labels=labels, title=title)
    report = Path("GRAPH_REPORT.md")
    report.write_text(f"Commit `{revision}`\n\n" + report.read_text(encoding="utf-8"), encoding="utf-8")


if __name__ == "__main__":
    render(*sys.argv[1:])
