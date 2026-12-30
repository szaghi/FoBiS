"""Regression tests for ParsedFile.sort_dependencies."""

from __future__ import annotations

import random

from fobis.ParsedFile import ParsedFile
from fobis.utils import dependency_closure


class _Node:
    def __init__(self, name: str) -> None:
        self.name = name
        self.pfile_dep: list[_Node] = []
        self.pfile_dep_all: list[_Node] = []
        self.order = 0

    def __repr__(self) -> str:
        return self.name


def _old_sort(nodes: list[_Node]) -> list[_Node]:
    """Reference for the pre-optimization pairwise implementation."""
    for dep in nodes:
        for other_dep in nodes:
            if other_dep != dep and dep in other_dep.pfile_dep_all:
                dep.order += 1
    return sorted(nodes, key=lambda node: node.order, reverse=True)


def _prepare(nodes: list[_Node]) -> None:
    for node in nodes:
        node.pfile_dep_all = dependency_closure(node)
        node.order = 0


def test_sort_dependencies_preserves_diamond_order():
    a, b, c, d = (_Node(name) for name in "abcd")
    a.pfile_dep, b.pfile_dep, c.pfile_dep = [b, c], [d], [d]
    nodes = [a, b, c, d]
    _prepare(nodes)

    expected = _old_sort(nodes.copy())
    expected_order = {node.name: node.order for node in nodes}
    for node in nodes:
        node.order = 0
    ParsedFile.sort_dependencies(a)

    assert a.pfile_dep_all == expected
    assert {node.name: node.order for node in nodes} == expected_order


def test_sort_dependencies_matches_pairwise_reference_on_random_dags():
    rng = random.Random(20261230)
    for _ in range(200):
        nodes = [_Node(f"f{i}") for i in range(rng.randint(1, 20))]
        for i, node in enumerate(nodes):
            node.pfile_dep = rng.sample(nodes[i + 1 :], rng.randint(0, min(4, len(nodes) - i - 1)))
        _prepare(nodes)
        root = nodes[0]

        expected = _old_sort(root.pfile_dep_all.copy())
        expected_order = {node.name: node.order for node in nodes}
        for node in nodes:
            node.order = 0
        ParsedFile.sort_dependencies(root)

        assert root.pfile_dep_all == expected
        assert {node.name: node.order for node in nodes} == expected_order
