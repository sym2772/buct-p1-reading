# 最小调用示例（示意，非正式案例答案）

> 本示例只说明接口与完整使用流程；正式评测使用平台固定的 3 个案例与两篇真实论文，不代表任何正式案例结果。

## 输入（示例）
- `/input/case.json`（示意）：`{"case_id": "demo-case", "output_contract": {"graph_summary": "str", "graph_path": "str"}}`
- `/input/corpus-manifest.json`（示意）：
  ```json
  [
    {"source_id": "paper-a", "doi": "10.1000/demo.a", "title": "Paper A", "license": "CC-BY"},
    {"source_id": "paper-b", "doi": "10.1000/demo.b", "title": "Paper B", "license": "CC-BY"}
  ]
  ```
- 材料（示意段落，非真实论文）：Paper A 第 `p3` 段写 `"TNF-alpha levels were detected by Western blot."`；Paper B 第 `p7` 段写 `"WB was used to measure TNF-α."`

## 调用
```text
python scripts/kg.py schema
python scripts/kg.py canonicalize --text "TNF-alpha"
python scripts/kg.py canonicalize --text "N.M.R."
python scripts/kg.py build --graph graph.json --manifest corpus-manifest.json --out graph.json
python scripts/kg.py query --graph graph.json --template neighbors --node n1
python scripts/kg.py query --graph graph.json --template nodes_by_type --type method
python scripts/kg.py query --graph graph.json --template paragraph --source paper-b --paragraph p7
python scripts/kg.py query --graph graph.json --template path --from n1 --to n3
```

## 草稿图（示意，非正式答案）
`graph.json`（示意，仅 3 节点 2 边 + 1 条跨篇对齐边）：
```json
{
  "case_id": "demo-case",
  "nodes": [
    {"id": "n1", "type": "method", "label": "Western blot",
     "aliases": [{"text": "Western blot", "source_id": "paper-a", "paragraph_id": "p3", "quote": "detected by Western blot"}]},
    {"id": "n2", "type": "material", "label": "TNF-alpha",
     "aliases": [{"text": "TNF-alpha", "source_id": "paper-a", "paragraph_id": "p3", "quote": "TNF-alpha levels"}]},
    {"id": "n3", "type": "material", "label": "TNF-α",
     "aliases": [{"text": "TNF-α", "source_id": "paper-b", "paragraph_id": "p7", "quote": "TNF-α"}]}
  ],
  "edges": [
    {"id": "e1", "rel": "measures", "from": "n1", "to": "n2",
     "source_id": "paper-a", "paragraph_id": "p3", "quote": "detected by Western blot", "strength": "high"},
    {"id": "e2", "rel": "same_as", "from": "n2", "to": "n3",
     "merge_basis": "原文一致缩写 TNF-alpha 与 TNF-α，归一 key 相同：tnfalpha"}
  ]
}
```

## 示意输出（示例）
`kg.py build` 会把 `n2`/`n3` 列入 `merge_candidates`（key 相同、跨篇待核实），并导出可读图谱；`kg.py query` 返回结果子图与每条证据的 `source_id`/`paragraph_id`/`quote`。
`result.json`（示意，仅展示结构）：
```json
{
  "case_id": "demo-case",
  "status": "partial",
  "graph_summary": "3 nodes / 3 edges / 1 merge_candidate",
  "graph_path": "/app/output/graph.json",
  "sources": [{"source_id": "paper-a", "paragraph_id": "p3", "quote": "detected by Western blot"}],
  "uncertainty": ["n2/n3 跨篇同义待据合并，暂以 same_as 边 + merge_basis 记录"],
  "change_records": [{"id": "c1", "action": "add_same_as", "node_from": "n2", "node_to": "n3", "basis": "tnfalpha 归一相同"}]
}
```

> 注意：正式评测使用平台固定的 3 个案例；本示例仅说明接口与流程，不代表任何正式案例结果。