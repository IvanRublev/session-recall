"""Markdown tree algorithm ported from PageIndex (pageindex/page_index_md.py).

PageIndex, Copyright (c) 2025 VectifyAI, MIT licence: https://github.com/VectifyAI/PageIndex

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and
associated documentation files (the "Software"), to deal in the Software without restriction,
including without limitation the rights to use, copy, modify, merge, publish, distribute,
sublicense, and/or sell copies of the Software, subject to the following conditions: the above
copyright notice and this permission notice shall be included in all copies or substantial
portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND.

Only the tree part is ported: `extract_node_text_content` (a node's text runs to the next heading)
and `build_tree_from_nodes` (a stack nests nodes by heading level). PageIndex's own heading
parser is not used: it makes nodes from bold-only lines and hides headings after an unclosed
code fence. The caller passes the headings it already knows.
"""


def build_tree(headings, line_count):
    """headings: [{"title", "level", "line_num" (1-based), ...extra}] in file order.

    Returns the nested tree; each node gets `end_line_num`, the last line of its own text.
    """
    nodes = []
    for i, h in enumerate(headings):
        end = headings[i + 1]["line_num"] - 1 if i + 1 < len(headings) else line_count
        nodes.append(dict(h, end_line_num=end))

    roots, stack = [], []
    for node in nodes:
        node["nodes"] = []
        while stack and stack[-1][1] >= node["level"]:
            stack.pop()
        (stack[-1][0]["nodes"] if stack else roots).append(node)
        stack.append((node, node["level"]))
    return _drop_empty_children(roots)


def _drop_empty_children(tree):
    for node in tree:
        if node["nodes"]:
            _drop_empty_children(node["nodes"])
        else:
            del node["nodes"]
    return tree
