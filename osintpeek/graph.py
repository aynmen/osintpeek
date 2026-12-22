"""Exports findings as a graph: JSON (nodes and edges) and Graphviz DOT."""

from __future__ import annotations

import json
from pathlib import Path

from .files import write_file
from .models import Result, Status
from .urls import host as host_of


class Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, dict] = {}
        self.edges: dict[tuple[str, str, str], dict] = {}

    def node(self, kind: str, value: str, **extra) -> str:
        key = f"{kind}:{value.lower()}"
        self.nodes.setdefault(key, {"id": key, "type": kind, "label": value}).update(extra)
        return key

    def edge(self, a: str, b: str, kind: str, weight: int) -> None:
        """`weight` is the confidence in the relation, from 0 to 100."""
        old = self.edges.get((a, b, kind))
        if a != b and (old is None or old["weight"] < weight):
            self.edges[a, b, kind] = {"source": a, "target": b, "type": kind, "weight": weight}

    def to_json(self) -> str:
        return json.dumps({"nodes": list(self.nodes.values()), "edges": list(self.edges.values())},
                          ensure_ascii=False, indent=2)

    def to_dot(self) -> str:
        shapes = {"person": "doubleoctagon", "username": "ellipse", "account": "box",
                  "domain": "hexagon", "email": "note", "address": "plaintext", "network": "folder"}
        lines = ["digraph osintpeek {", "  rankdir=LR;"]
        lines += [f"  {_q(n['id'])} [label={_q(n['label'])}, shape={shapes.get(n['type'], 'box')}];"
                  for n in self.nodes.values()]
        lines += [f"  {_q(e['source'])} -> {_q(e['target'])} [label={_q(e['type'])}, "
                  f"weight={e['weight']}, penwidth={0.5 + e['weight'] / 40:.1f}];"
                  for e in self.edges.values()]
        return "\n".join([*lines, "}"]) + "\n"

    def write(self, directory: Path) -> list[Path]:
        paths = [directory / "graph.json", directory / "graph.dot"]
        for path, text in zip(paths, (self.to_json(), self.to_dot()), strict=True):
            write_file(path, text)
        return paths


def _q(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def people_graph(results: list[Result], groups: list[dict], trail: list[dict] = ()) -> Graph:
    graph = Graph()
    for step in trail:
        a, b = (graph.node("email" if "@" in step[k] else "username", step[k]) for k in ("from", "to"))
        graph.edge(a, b, "leads_to", 30 if step["why"].startswith("guess") else 70)
    accounts = {}
    for r in results:
        if r.status is not Status.FOUND:
            continue
        account = accounts[r.site, r.username.lower()] = graph.node(
            "account", f"{r.site}: {r.username}", url=r.url, score=r.score)
        # The username exists on the site. That says nothing about who owns it.
        if "name_search" not in r.reasons:
            graph.edge(graph.node("username", r.username), account, "used_on", r.score)
        if r.facts.get("email"):
            graph.edge(account, graph.node("email", r.facts["email"]), "mentions", 90)
        host = host_of(r.facts.get("website", ""))
        if host:
            graph.edge(account, graph.node("domain", host.removeprefix("www.")), "mentions", 80)
        for link in r.links:
            graph.edge(account, graph.node("account", f"{link['site']}: {link['username']}",
                                           url=link["url"]), "links_to", 90)
    for number, group in enumerate(groups, 1):
        names = group["facts"].get("name")
        person = graph.node("person", f"{names[0]['value'] if names else '?'} #{number}")
        for a in group["accounts"]:
            graph.edge(person, accounts[a["site"], a["username"].lower()], "owns", a["score"])
    return graph


def domain_graph(domain: str, subdomains: list, records: dict | None = None) -> Graph:
    graph = Graph()
    top = graph.node("domain", domain)
    for kind, relation in (("MX", "mail_server"), ("NS", "name_server")):
        for value in (records or {}).get(kind, []):
            server = value.split()[-1].rstrip(".").lower()  # MX: "10 mail.example.com"
            if server:
                graph.edge(top, graph.node("domain", server), relation, 100)
    for s in subdomains:
        node = graph.node("domain", s.name, state=s.state)
        graph.edge(top, node, "has_subdomain", 100 if s.addresses or s.cname else 50)
        for target in s.cname:
            graph.edge(node, graph.node("domain", target), "resolves_to", 100)
        for address in s.addresses:
            graph.edge(node, graph.node("address", address), "resolves_to", 100)
        if s.network and s.addresses:
            graph.edge(graph.node("address", s.addresses[0]), graph.node("network", s.network), "part_of", 100)
        for person in s.related:
            graph.edge(graph.node("username", person), node, "mentions", 40)
    return graph
