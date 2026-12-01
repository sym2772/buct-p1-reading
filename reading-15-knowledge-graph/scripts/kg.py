#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文献知识图谱构建的零依赖确定性脚手架（literature-knowledge-graph）。

该脚本负责可复核的确定性部分；模型负责从论文原文中真正抽取实体与关系，
脚本负责：受控 schema、别名/缩写/大小写归一、每条边绑定 source_id +
paragraph_id + 原文短引、图 JSON 导出与校验，以及至少 3 个查询模板。
同一物理论文的多个文件格式必须映射为同一论文级 source_id，不得当作跨篇证据。

用法：
  python scripts/kg.py schema
  python scripts/kg.py canonicalize --text "TNF-alpha"
  python scripts/kg.py canonicalize --text "N.M.R."
  python scripts/kg.py build --graph graph.json --manifest corpus-manifest.json --out graph.json
  python scripts/kg.py query --graph graph.json --template neighbors --node n1
  python scripts/kg.py query --graph graph.json --template nodes_by_type --type method
  python scripts/kg.py query --graph graph.json --template paragraph --source primary --paragraph p1
  python scripts/kg.py query --graph graph.json --template relation --rel uses
  python scripts/kg.py query --graph graph.json --template path --from n1 --to n3
  python scripts/kg.py --self-test

退出码：0 通过；1 校验/自测失败；2 参数或文件错误。
"""
import argparse
import json
import os
import re
import sys
import unicodedata

# 输出统一为 UTF-8，避免 Windows 控制台/管道的代码页差异污染 JSON 与帮助文本。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass

_SCHEMA_VERSION = "1.0"

# 受控实体类型（文献知识图谱中的科研对象）
ENTITY_TYPES = {
    "researcher": "研究者（作者/机构/课题组等）",
    "material": "材料/对象（试剂、细胞株、样品、化合物等物理对象）",
    "method": "方法/技术（实验方法、算法、检测手段）",
    "task": "任务/数据集/基准（数据集、评测任务、对照试验）",
    "metric": "指标/测度（准确率、p 值、表达量、尺寸等可测变量）",
    "finding": "结论/发现（原文明确报告的发现或主张）",
    "condition": "实验条件（样本量、剂量、温度、纳入标准等）",
    "concept": "概念/术语（暂时无法归入以上类型的科研术语）",
}

# 受控关系类型（方向为 from --rel--> to，语义见说明）
RELATION_TYPES = {
    "uses": "from 使用/采用 to（方法使用材料、研究使用数据集等）",
    "measures": "from 度量/检测 to（方法度量指标，任务输出指标等）",
    "compares": "from 与 to 构成比较（比较对象与基线/对照）",
    "outperforms": "from 优于 to（必须有原文直接比较证据）",
    "supports": "from 支持 to（证据支持结论/主张）",
    "contradicts": "from 与 to 矛盾/冲突（来自原文的冲突报告）",
    "part_of": "from 是 to 的组成部分（条件属于任务，指标属于实验等）",
    "same_as": "from 与 to 为同一对象（跨篇/别名对齐，须有 merge_basis）",
    "reports": "from 报告/得出 to（研究/论文报告发现）",
}

# 证据强度受控值
EVIDENCE_STRENGTH = {"high", "medium", "low", "co_occurrence"}

# 证据定位字段（实体出现的别名、边的事实依据都必须携带）
EVIDENCE_FIELDS = ["source_id", "paragraph_id", "quote"]

# 结果状态受控值（与 verify_contract.py 一致）
_STATUS_ALLOWED = {"ok", "partial", "error", "failed", "pending", "skipped"}

# 希腊字母 -> 拉丁展开（正文行内公式被线性化后常见）
_GREEK = {
    "\u03b1": "alpha",  # α
    "\u03b2": "beta",  # β
    "\u03b3": "gamma",  # γ
    "\u03b4": "delta",  # δ
    "\u03b5": "epsilon",  # ε
    "\u03bc": "mu",  # μ
    "\u03c0": "pi",  # π
    "\u03c3": "sigma",  # σ
    "\u03c4": "tau",  # τ
    "\u03c6": "phi",  # φ
    "\u03c9": "omega",  # ω
}

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")

# 查询模板（>=3）
QUERY_TEMPLATES = {
    "neighbors": "返回节点及其直接邻居与相连边（子图）",
    "nodes_by_type": "按实体类型列出节点",
    "paragraph": "返回锚定到指定 source_id + paragraph_id 的全部节点/边证据",
    "relation": "列出指定关系类型的全部边",
    "path": "返回两个节点之间的最短路径（按边），无法确定时明确说明",
}


def _greek_to_latin(text):
    return "".join(_GREEK.get(ch, ch) for ch in text)


def _tokenize(text):
    return _TOKEN_RE.findall(_greek_to_latin(unicodedata.normalize("NFKC", text or "")))


def _camel_parts(tok):
    """把 camelCase/数字串拆成可读片段，用于缩写首字母展开（IL-6 -> InterLeukin-6）。"""
    parts = re.findall(r"[0-9]+|[A-Z]+(?=[A-Z]|$)|[A-Z]?[a-z]+", tok)
    return [p for p in parts if p] or [tok]


def canonicalize(surface, known=None):
    """把一个表面字符串归一为 {surface, normalized, key, acro}。

    normalized：小写、希腊字母拉丁化、连续空白折叠后的词组。
    key：去掉全部标点/空白/连字符后的字母数字串（用于字号与标点归一）。
    acro：摘要串。原串中的全大写短词（缩写）整体保留，其余词取首字符级片段；
          用于推动缩写展开（如 TNF-α 与 tumor necrosis factor alpha）。
    known：可选 {缩写小写: 展开后 key} 别名表，用于需要人工依据的展开。
    """
    tokens = _tokenize(surface)
    normalized_words = []
    acro_parts = []
    for tok in tokens:
        low = tok.lower()
        normalized_words.append(low)
        if tok.isupper() and any(ch.isalpha() for ch in tok) and len(tok) <= 12:
            acro_parts.append(low)
        else:
            for part in _camel_parts(tok):
                acro_parts.append(part[0].lower())
    key = "".join(normalized_words)
    acro = "".join(acro_parts)
    known = known or {}
    # 用已知别名表对 key 做受控展开（仅当提供明确依据时）
    resolved_key = []
    for w in normalized_words:
        resolved_key.append(known.get(w, known.get(key, w)))
    resolved = "".join(resolved_key)
    return {
        "surface": surface,
        "normalized": " ".join(normalized_words),
        "key": key,
        "acro": acro,
        "resolved_key": resolved,
    }


def looks_same(a, b, known=None):
    """保守判断两个表面字符串是否可能是同一对象。

    返回 (bool, reason)。它只给“候选”，不代替合并决定：真正的合并必须通过
    same_as 边并记录 merge_basis；同名冲突或证据不足时保留为不同节点。
    """
    if not a or not b:
        return False, "empty"
    ca = canonicalize(a, known)
    cb = canonicalize(b, known)
    if ca["key"] == cb["key"]:
        return True, "key_equal"
    if len(ca["acro"]) >= 2 and ca["acro"] == cb["acro"]:
        return True, "acro_equal"
    if known and ca["resolved_key"] and ca["resolved_key"] == cb["resolved_key"]:
        return True, "known_alias"
    return False, None


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def paper_key(source_id, manifest=None):
    """把 source_id 归到论文级键：有 manifest 时用其 doi；无 manifest 时假设
    source_id 本身已是论文级标识。同一论文多个文件格式因此共享同一键。"""
    if manifest:
        for entry in _as_list(manifest):
            if isinstance(entry, dict) and entry.get("source_id") == source_id:
                return entry.get("doi") or entry.get("id") or source_id
    return source_id


def _iter_source_ids_of_node(node):
    seen = []
    for alias in node.get("aliases", []):
        sid = alias.get("source_id")
        if sid and sid not in seen:
            seen.append(sid)
    for sid in node.get("source_ids", []):
        if sid and sid not in seen:
            seen.append(sid)
    return seen


def validate_graph(graph, manifest=None):
    """校验并归一化一个草稿图，返回 (problems, enriched_graph)。"""
    problems = []
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])

    if not isinstance(nodes, list):
        problems.append("nodes 必须是数组")
        return problems, graph
    if not isinstance(edges, list):
        problems.append("edges 必须是数组")
        return problems, graph

    node_by_id = {}
    enriched_nodes = []
    for idx, node in enumerate(nodes):
        loc = "nodes[%d]" % idx
        if not isinstance(node, dict):
            problems.append("%s 必须是对象" % loc)
            continue
        nid = node.get("id")
        if not isinstance(nid, str) or not nid.strip():
            problems.append("%s 缺少非空 id" % loc)
            continue
        if nid in node_by_id:
            problems.append("%s id 重复: %s" % (loc, nid))
        node_by_id[nid] = node
        etype = node.get("type")
        if etype not in ENTITY_TYPES:
            problems.append("%s type 必须是受控实体类型之一: %s" % (loc, sorted(ENTITY_TYPES)))
        if not isinstance(node.get("label"), str) or not node["label"].strip():
            problems.append("%s 缺少非空 label" % loc)

        canon = node.get("canonical") or canonicalize(node.get("label", ""))
        if isinstance(canon, dict):
            canon = canon.get("key")
        alias_list = []
        for alias in node.get("aliases", []):
            if not isinstance(alias, dict):
                problems.append("%s aliases 条目必须是对象" % loc)
                continue
            missing = [f for f in EVIDENCE_FIELDS if not alias.get(f)]
            if missing:
                problems.append("%s 别名证据缺少字段: %s" % (loc, missing))
            alias_list.append(alias)
        enriched_nodes.append({
            "id": nid,
            "type": etype,
            "label": node["label"].strip(),
            "canonical": canon,
            "aliases": alias_list,
            "source_ids": _iter_source_ids_of_node(node),
            "papers": sorted({paper_key(s, manifest) for s in _iter_source_ids_of_node(node)}),
            "notes": node.get("notes", ""),
            "merge_basis": node.get("merge_basis", ""),
        })

    # 节点聚类：按 key（确定）与 acro（候选缩写展开，需依据）
    key_groups = {}
    acro_groups = {}
    for node in enriched_nodes:
        key_groups.setdefault(node["canonical"], []).append(node["id"])
        acro_groups.setdefault(canonicalize(node["label"])["acro"], []).append(node["id"])

    merge_candidates = []
    for key, ids in key_groups.items():
        if len(ids) > 1:
            papers = set()
            for nid in ids:
                for n in enriched_nodes:
                    if n["id"] == nid:
                        papers.update(n["source_ids"])
            cross = len({paper_key(s, manifest) for s in papers}) > 1
            merge_candidates.append({
                "kind": "key_equal",
                "key": key,
                "node_ids": ids,
                "cross_paper": cross,
                "action": "needs_basis_or_conflict_check" if cross else "surface_same",
            })
    for acro, ids in acro_groups.items():
        if len(ids) > 1:
            already = {tuple(sorted(m["node_ids"])) for m in merge_candidates}
            if tuple(sorted(ids)) not in already:
                merge_candidates.append({
                    "kind": "acro_candidate",
                    "acro": acro,
                    "node_ids": ids,
                    "cross_paper": False,
                    "action": "needs_basis",
                })

    # 跨篇候选同一对象：同 key 或同 acro 但落在不同论文级 source_id
    cross_pairs = []
    for i in range(len(enriched_nodes)):
        for j in range(i + 1, len(enriched_nodes)):
            n1 = enriched_nodes[i]
            n2 = enriched_nodes[j]
            p1 = {paper_key(s, manifest) for s in n1["source_ids"]}
            p2 = {paper_key(s, manifest) for s in n2["source_ids"]}
            if p1 and p2 and not (p1 & p2):
                cn1 = canonicalize(n1["label"])
                cn2 = canonicalize(n2["label"])
                if cn1["key"] == cn2["key"] or (cn1["acro"] and cn1["acro"] == cn2["acro"]):
                    cross_pairs.append({
                        "node_a": n1["id"],
                        "node_b": n2["id"],
                        "papers_a": sorted(p1),
                        "papers_b": sorted(p2),
                        "hint": "cross_paper_candidate_needs_basis",
                    })

    enriched_edges = []
    for idx, edge in enumerate(edges):
        loc = "edges[%d]" % idx
        if not isinstance(edge, dict):
            problems.append("%s 必须是对象" % loc)
            continue
        rel = edge.get("rel")
        if rel not in RELATION_TYPES:
            problems.append("%s rel 必须是受控关系类型之一: %s" % (loc, sorted(RELATION_TYPES)))
        for end in ("from", "to"):
            if edge.get(end) not in node_by_id:
                problems.append("%s %s 指向不存在的节点: %r" % (loc, end, edge.get(end)))
        if rel == "same_as":
            if not edge.get("merge_basis"):
                problems.append("%s same_as 边必须提供 merge_basis" % loc)
        else:
            missing = [f for f in EVIDENCE_FIELDS if not edge.get(f)]
            if missing:
                problems.append("%s 边证据缺少字段: %s" % (loc, missing))
            strength = edge.get("strength")
            if strength and strength not in EVIDENCE_STRENGTH:
                problems.append("%s strength 必须是 %s 之一" % (loc, sorted(EVIDENCE_STRENGTH)))
        enriched_edges.append({
            "rel": rel,
            "from": edge.get("from"),
            "to": edge.get("to"),
            "source_id": edge.get("source_id", ""),
            "paragraph_id": edge.get("paragraph_id", ""),
            "quote": edge.get("quote", ""),
            "strength": edge.get("strength", "medium"),
            "condition": edge.get("condition", ""),
            "negated": bool(edge.get("negated", False)),
            "merge_basis": edge.get("merge_basis", ""),
            "id": edge.get("id", "e%d" % idx),
        })

    enriched = {
        "schema_version": _SCHEMA_VERSION,
        "case_id": graph.get("case_id", ""),
        "ontology": {"entity_types": ENTITY_TYPES, "relation_types": RELATION_TYPES,
                     "evidence_fields": EVIDENCE_FIELDS, "evidence_strength": sorted(EVIDENCE_STRENGTH)},
        "nodes": enriched_nodes,
        "edges": enriched_edges,
        "meta": {
            "node_count": len(enriched_nodes),
            "edge_count": len(enriched_edges),
            "merge_candidates": merge_candidates,
            "cross_paper_candidates": cross_pairs,
            "src_paper_ids": sorted({paper_key(s, manifest) for n in enriched_nodes for s in n["source_ids"]}),
            "query_templates": dict(QUERY_TEMPLATES),
            "note": "同篇多种文件格式已按论文级 source_id 合并计数，不构成跨篇证据",
        },
    }
    return problems, enriched


def load_graph(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except OSError as exc:
        raise SystemExit("[graph] 无法读取 %s: %s" % (path, exc))
    except ValueError as exc:
        raise SystemExit("[graph] 不是合法 UTF-8 JSON: %s" % (exc))


def load_manifest(path):
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise SystemExit("[manifest] 无法读取 %s: %s" % (path, exc))
    except ValueError as exc:
        raise SystemExit("[manifest] 不是合法 UTF-8 JSON: %s" % (exc))
    if isinstance(data, dict):
        return data.get("papers") or data.get("entries") or data.get("files") or [data]
    return data


def _node_index(graph):
    return {n["id"]: n for n in graph.get("nodes", [])}


def _edge_index(graph):
    return {e["id"]: e for e in graph.get("edges", [])}


def query_neighbors(graph, node):
    nodes = _node_index(graph)
    out_edges = [e for e in graph.get("edges", []) if e["from"] == node or e["to"] == node]
    nbr_ids = []
    for e in out_edges:
        if e["from"] == node:
            nbr_ids.append(e["to"])
        else:
            nbr_ids.append(e["from"])
    sub = {
        "query": {"template": "neighbors", "node": node},
        "node": nodes.get(node),
        "neighbors": [nodes.get(i) for i in dict.fromkeys(nbr_ids) if i in nodes],
        "edges": out_edges,
        "undetermined": [] if node in nodes else ["节点不存在: %s" % node],
    }
    return sub


def query_nodes_by_type(graph, etype):
    hits = [n for n in graph.get("nodes", []) if n.get("type") == etype]
    return {
        "query": {"template": "nodes_by_type", "type": etype},
        "count": len(hits),
        "nodes": hits,
        "undetermined": [] if hits else ["无该类型节点: %s" % etype],
    }


def query_paragraph(graph, source, paragraph):
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    node_hits = []
    for n in nodes:
        for alias in n.get("aliases", []):
            if alias.get("source_id") == source and alias.get("paragraph_id") == paragraph:
                node_hits.append({"node_id": n["id"], "alias": alias})
                break
    edge_hits = [e for e in edges if e.get("source_id") == source and e.get("paragraph_id") == paragraph]
    return {
        "query": {"template": "paragraph", "source": source, "paragraph": paragraph},
        "nodes": node_hits,
        "edges": edge_hits,
        "undetermined": [] if (node_hits or edge_hits) else ["该段落定位无证据: %s/%s" % (source, paragraph)],
    }


def query_relation(graph, rel):
    hits = [e for e in graph.get("edges", []) if e.get("rel") == rel]
    return {
        "query": {"template": "relation", "rel": rel},
        "count": len(hits),
        "edges": hits,
        "undetermined": [] if hits else ["无该关系类型的边: %s" % rel],
    }


def query_path(graph, src, dst):
    nodes = _node_index(graph)
    if src not in nodes:
        return {"query": {"template": "path", "from": src, "to": dst}, "undetermined": ["起点节点不存在: %s" % src]}
    if dst not in nodes:
        return {"query": {"template": "path", "from": src, "to": dst}, "undetermined": ["终点节点不存在: %s" % dst]}

    adj = {n["id"]: [] for n in graph.get("nodes", [])}
    edge_of = {}
    for e in graph.get("edges", []):
        adj.setdefault(e["from"], []).append(e["to"])
        adj.setdefault(e["to"], []).append(e["from"])
        edge_of[(e["from"], e["to"])] = e
        edge_of[(e["to"], e["from"])] = e

    from collections import deque
    q = deque([src])
    prev = {src: None}
    while q:
        cur = q.popleft()
        if cur == dst:
            break
        for nxt in adj.get(cur, []):
            if nxt not in prev:
                prev[nxt] = cur
                q.append(nxt)
    if dst not in prev:
        return {"query": {"template": "path", "from": src, "to": dst}, "undetermined": ["两点间无路径（无法确定关系）"]}
    chain = []
    cur = dst
    while cur != src:
        nxt = prev[cur]
        chain.append(edge_of.get((nxt, cur)))
        cur = nxt
    chain.reverse()
    order = [src]
    cur = src
    for e in chain:
        nxt = e["to"] if e["from"] == cur else e["from"]
        order.append(nxt)
        cur = nxt
    return {
        "query": {"template": "path", "from": src, "to": dst},
        "node_sequence": order,
        "edges": chain,
        "undetermined": [],
    }


def run_query(graph, template, **kwargs):
    if template == "neighbors":
        return query_neighbors(graph, kwargs.get("node"))
    if template == "nodes_by_type":
        return query_nodes_by_type(graph, kwargs.get("type"))
    if template == "paragraph":
        return query_paragraph(graph, kwargs.get("source"), kwargs.get("paragraph"))
    if template == "relation":
        return query_relation(graph, kwargs.get("rel"))
    if template == "path":
        return query_path(graph, kwargs.get("from"), kwargs.get("to"))
    raise SystemExit("[query] 未知查询模板: %s（可选: %s）" % (template, sorted(QUERY_TEMPLATES)))


def _self_test():
    import shutil

    base = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        ".self_test_%d" % os.getpid())
    os.makedirs(base, exist_ok=True)
    try:
        # 1) 归一：大小写、标点、连字符、希腊字母
        assert canonicalize("Western Blot")["key"] == canonicalize("western blot")["key"]
        assert canonicalize("N.M.R.")["key"] == canonicalize("nmr")["key"]
        assert canonicalize("IL-6")["key"] == canonicalize("il6")["key"]
        assert canonicalize("TNF-\u03b1")["key"] == canonicalize("TNF-alpha")["key"]
        # 2) 缩写展开候选（acro）：TNF 与全文；IL-6 与 Hyphenated 全称
        assert looks_same("TNF", "tumor necrosis factor")[0]
        assert looks_same("TNF-\u03b1", "tumor necrosis factor alpha")[0]
        assert looks_same("InterLeukin-6", "IL-6")[0]
        # 3) 不同对象不被错误合并
        assert not looks_same("IL-6", "TNF-\u03b1")[0]
        # 4) 已知别名表受控展开
        assert looks_same("WB", "western blotting", known={"wb": "westernblot"})[0]

        # 5) 图校验与导出：同篇两格式不构成跨篇
        manifest = [
            {"source_id": "primary-xml", "doi": "10.1000/paper-a", "title": "Paper A"},
            {"source_id": "primary-md", "doi": "10.1000/paper-a", "title": "Paper A"},
            {"source_id": "secondary", "doi": "10.1000/paper-b", "title": "Paper B"},
        ]
        graph = {
            "case_id": "self-test-case",
            "nodes": [
                {"id": "n1", "type": "method", "label": "Western blot",
                 "aliases": [{"text": "Western blot", "source_id": "primary-xml", "paragraph_id": "p1", "quote": "Western blot (WB) analysis"}]},
                {"id": "n2", "type": "method", "label": "western blot",
                 "aliases": [{"text": "Western blotting", "source_id": "secondary", "paragraph_id": "p9", "quote": "by Western blotting"}]},
                {"id": "n3", "type": "material", "label": "TNF-\u03b1",
                 "aliases": [{"text": "TNF-\u03b1", "source_id": "secondary", "paragraph_id": "p3", "quote": "TNF-\u03b1 level"}]},
            ],
            "edges": [
                {"id": "e1", "rel": "uses", "from": "n1", "to": "n3",
                 "source_id": "primary-xml", "paragraph_id": "p2", "quote": "detected by Western blot", "strength": "high"},
                {"id": "e2", "rel": "same_as", "from": "n1", "to": "n2",
                 "merge_basis": "key_equal: 大小写/笔误归一，同一方法名"},
                {"id": "e3", "rel": "reports", "from": "n2", "to": "n3",
                 "source_id": "secondary", "paragraph_id": "p3", "quote": "reported TNF-\u03b1", "strength": "medium"},
            ],
        }
        problems, enriched = validate_graph(graph, manifest)
        assert not problems, problems
        assert enriched["meta"]["node_count"] == 3 and enriched["meta"]["edge_count"] == 3
        # 两个文件格式映射同一论文 doi，src_paper_ids 只含两篇论文
        assert len(enriched["meta"]["src_paper_ids"]) == 2, enriched["meta"]["src_paper_ids"]

        graph_path = os.path.join(base, "graph.json")
        with open(graph_path, "w", encoding="utf-8") as fh:
            json.dump(enriched, fh, ensure_ascii=False)

        # 6) 查询模板（>=3）：neighbors / nodes_by_type / paragraph / relation / path
        sub = run_query(enriched, "neighbors", node="n1")
        assert sub["node"]["id"] == "n1" and len(sub["edges"]) >= 1
        by_type = run_query(enriched, "nodes_by_type", type="method")
        assert by_type["count"] == 2
        para = run_query(enriched, "paragraph", source="secondary", paragraph="p3")
        assert len(para["edges"]) >= 1
        rel = run_query(enriched, "relation", rel="uses")
        assert rel["count"] == 1
        path = run_query(enriched, "path", **{"from": "n1", "to": "n3"})
        assert path["node_sequence"][0] == "n1" and path["node_sequence"][-1] == "n3"

        # 7) 缺证据的边必须被拒绝
        bad = {"case_id": "bad", "nodes": [{"id": "x", "type": "method", "label": "X"}],
               "edges": [{"rel": "uses", "from": "x", "to": "x", "source_id": "s", "paragraph_id": "", "quote": "q"}]}
        bproblems, _ = validate_graph(bad)
        assert any("paragraph_id" in p for p in bproblems), bproblems
    finally:
        shutil.rmtree(base, ignore_errors=True)

    print("self-test OK")
    return 0


def _write_json(path, payload):
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
    except OSError as exc:
        raise SystemExit("[write] 无法写 %s: %s" % (path, exc))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="文献知识图谱构建的零依赖确定性脚手架（schema/归一/证据/导出/查询）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例命令（与 SKILL.md 一致）：\n"
            "  python scripts/kg.py schema\n"
            "  python scripts/kg.py canonicalize --text \"TNF-alpha\"\n"
            "  python scripts/kg.py canonicalize --text \"N.M.R.\"\n"
            "  python scripts/kg.py build --graph graph.json --manifest corpus-manifest.json --out graph.json\n"
            "  python scripts/kg.py query --graph graph.json --template neighbors --node n1\n"
            "  python scripts/kg.py query --graph graph.json --template nodes_by_type --type method\n"
            "  python scripts/kg.py query --graph graph.json --template paragraph --source primary --paragraph p1\n"
            "  python scripts/kg.py query --graph graph.json --template relation --rel uses\n"
            "  python scripts/kg.py query --graph graph.json --template path --from n1 --to n3\n"
            "  python scripts/kg.py --self-test\n"
        ),
    )
    parser.add_argument("--self-test", action="store_true", help="运行内建自测（无网络、无第三方依赖）")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("schema", help="打印受控实体/关系 schema 与证据字段")

    cp = sub.add_parser("canonicalize", help="归一表面字符串（别名/缩写/大小写）")
    cp.add_argument("--text", required=True, help="待归一表面字符串")
    cp.add_argument("--known", help="可选 JSON 别名表，如 '{\"wb\":\"westernblot\"}'")

    bp = sub.add_parser("build", help="校验/归一/导出图 JSON")
    bp.add_argument("--graph", required=True, help="草稿图 JSON 路径")
    bp.add_argument("--manifest", help="corpus-manifest.json 路径（可选，用于论文级归并）")
    bp.add_argument("--out", help="输出图 JSON 路径（缺省覆盖输入）")
    bp.add_argument("--strict", action="store_true", help="存在校验问题即以退出码 1 结束")

    qp = sub.add_parser("query", help="运行查询模板（至少 neighbors/paragraph/.../path）")
    qp.add_argument("--graph", required=True, help="图 JSON 路径")
    qp.add_argument("--template", required=True, choices=sorted(QUERY_TEMPLATES), help="查询模板")
    qp.add_argument("--node")
    qp.add_argument("--type")
    qp.add_argument("--source")
    qp.add_argument("--paragraph")
    qp.add_argument("--rel")
    qp.add_argument("--from")
    qp.add_argument("--to")

    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    if args.cmd == "schema":
        print(json.dumps({
            "schema_version": _SCHEMA_VERSION,
            "entity_types": ENTITY_TYPES,
            "relation_types": RELATION_TYPES,
            "relation_direction": "from --rel--> to",
            "evidence_fields": EVIDENCE_FIELDS,
            "evidence_strength": sorted(EVIDENCE_STRENGTH),
            "note": "位置字段 paragraph_id 为组织方 JATS 段落 ID，不是 PDF 页码",
        }, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "canonicalize":
        known = None
        if args.known:
            try:
                known = json.loads(args.known)
            except ValueError as exc:
                raise SystemExit("[canonicalize] --known 不是合法 JSON: %s" % exc)
        print(json.dumps(canonicalize(args.text, known), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "build":
        graph = load_graph(args.graph)
        manifest = load_manifest(args.manifest)
        problems, enriched = validate_graph(graph, manifest)
        if problems:
            for p in problems:
                print("FAIL: %s" % p)
            if args.strict:
                return 1
        out = args.out or args.graph
        _write_json(out, enriched)
        print("wrote %s (nodes=%d, edges=%d, problems=%d)" % (
            out, len(enriched["nodes"]), len(enriched["edges"]), len(problems)))
        return 0 if not problems else 1

    if args.cmd == "query":
        graph = load_graph(args.graph)
        result = run_query(graph, args.template,
                           node=args.node, type=args.type, source=args.source,
                           paragraph=args.paragraph, rel=args.rel,
                           **{"from": getattr(args, "from"), "to": args.to})
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    parser.error("需要子命令（schema/canonicalize/build/query）或 --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main())