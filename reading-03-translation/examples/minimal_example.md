# 最小调用示例（示意，非正式案例答案）

> **注意：本文件是示意文档，不冒充任何正式案例结果。** 正式评测使用平台固定的 3 个案例作为输入与白板；本例仅说明接口与完整流程。

## 输入（示例）
`/input/task.md`：把下面这段摘要从英文译为中文，术语统一，数字、单位与文献编号保持不变。
`/input/materials.txt`（示意段落）：
```
The yield was 12.5% at 37 °C for n=12 samples, as shown in Figure 3 and Table 2, consistent with [3,5].
```

## 调用
```bash
python3 scripts/translate.py split --text-file /input/materials.txt
python3 scripts/translate.py terms --text-file /input/materials.txt
python3 scripts/translate.py protect --text-file /input/materials.txt
python3 scripts/translate.py align --source-file /input/materials.txt --target-file /app/output/translation.md
python3 scripts/translate.py check --source-file /input/materials.txt --target-file /app/output/translation.md
python3 scripts/translate.py --self-test
```

## 示意输出（示例，仅展示结构）
`alignment.json`（示意，非正式结果）：
```json
{"records": [{"index": 1, "source_id": "p1", "target_id": "p1", "status": "aligned", "source": "The yield was 12.5% ...", "target": "产率 12.5% ..."}], "summary": {"source_paragraphs": 1, "target_paragraphs": 1, "aligned": 1}}
```

`invariants.json`（示意：`check` 通过时结论为 ok）：
```json
{"conclusion": "ok", "issues": []}
```

`result.json` 必须保留输入 `case_id` 与全部 `output_contract` 字段，并诚实填写 `status`、`sources`、`uncertainty`、`change_records`。

> 正式评测使用平台固定的 3 个案例；本示例仅说明接口与流程，不代表任何正式案例结果。