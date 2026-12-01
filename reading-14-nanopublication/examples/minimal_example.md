# 最小调用示例（示意，非正式案例答案）

> 正式评测使用平台固定的 3 个案例，本示例仅说明接口与流程，不代表任何正式案例结果。

## 输入（示例）
`/input/task.md`：把材料中的结论拆成原子断言并绑定证据。
材料（示意段落，`/input/material.txt`）：
```
化合物A抑制该激酶，并且其IC50为12.3uM，48h测得。结果见Figure 2。
```

## 调用
```bash
python3 scripts/nanopub.py split --text-file /app/work/material.txt --lang zh
python3 scripts/nanopub.py record --id a1 --text "化合物A在48h的IC50为12.3uM" --subject "化合物A" --predicate "IC50=12.3uM@48h" --object "12.3uM" --direction s_to_o --evidence-quote "IC50为12.3uM，48h测得" --evidence-location "Results 3.2 第2段 Figure 2" --source-id src1
python3 scripts/nanopub.py source --id src1 --title "Example Paper" --authors "Alice; Bob" --year 2020 --doi "10.1000/example"
python3 scripts/nanopub.py validate --input /app/output/result.json
python3 scripts/verify_contract.py --input /input/case.json --output /app/output/result.json
```

## 示意输出（示例）
`split` 示意（仅展示一条候选）：
```json
{"id": "c2", "text": "其IC50为12.3uM，48h测得", "span": [12, 32], "sentence": 1, "clause": 2, "kind": "clause"}
```

`record` 示意（一条断言，`nanopublications[]` 成员）：
```json
{
  "id": "a1",
  "text": "化合物A在48h的IC50为12.3uM",
  "subject": "化合物A",
  "predicate": "IC50=12.3uM@48h",
  "object": "12.3uM",
  "direction": "s_to_o",
  "polarity": "positive",
  "modality": "factual",
  "condition": "",
  "scope": "",
  "confidence": "high",
  "basis": "direct_quote",
  "evidence": [{"quote": "IC50为12.3uM，48h测得", "location": "Results 3.2 第2段 Figure 2", "kind": "direct_quote", "page": "4"}],
  "source_id": "src1"
}
```

> 说明：以上均为示意，数据为编造的示例值，仅演示接口与字段结构；`validate` 的 PASS 与 `verify_contract.py` 的 PASS 表示结构/契约通过。