# 最小调用示例（示意，非正式案例答案）

> 注意：正式评测使用平台固定的 3 个科研案例；本示例仅说明接口与流程，不代表任何正式案例结果。

## 输入（示例）
`/input/task.md`：请解析材料、恢复双栏阅读顺序、剥离页眉页脚，并把关键结论指回页码。
`/input/material.pdf`（示意材料，仅用来说明流程，实际材料以 `/input` 为准）：
```
第 1 页标题（跨栏）
左栏第 1 段…     右栏第 1 段…
左栏第 2 段…     右栏第 2 段…
```

## 调用
```bash
python3 scripts/parse_doc.py discover --input-dir DIR
python3 scripts/parse_doc.py extract --file FILE --tool pdf-text-tool --out RAW.json
python3 scripts/parse_doc.py blocks --doc RAW.json --out BLOCKS.json
python3 scripts/parse_doc.py headers --doc BLOCKS.json --strip --out CLEAN.json
python3 scripts/parse_doc.py verify --doc CLEAN.json
```

## 示意输出（示例，仅展示接口形态）
`parsed_document.json`（示意，仅一页两栏两块的简化形态）：
```json
{
  "source": "/input/material.pdf",
  "type": "pdf",
  "pages": [
    {
      "page": 1,
      "page_label": "1",
      "layout": {"columns": 2, "method": "geometry", "confidence": "high"},
      "blocks": [
        {"block_id": "p1-b1", "region": "spanning", "kind": "heading",
         "text": "第 1 页标题（跨栏）", "unreadable": false},
        {"block_id": "p1-b2", "region": "left", "kind": "paragraph",
         "text": "左栏第 1 段…", "unreadable": false},
        {"block_id": "p1-b3", "region": "right", "kind": "paragraph",
         "text": "右栏第 1 段…", "unreadable": false}
      ]
    }
  ],
  "verbatim_spans": [],
  "unreadable_blocks": []
}
```

对应的 `result.json`（示意）会保留 `case_id` 与全部 `output_contract` 字段，并附带 `status`/`sources`/`uncertainty`/`change_records`。以上均为示意，正式结果由平台固定案例实际运行产生。