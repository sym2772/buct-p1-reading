# 最小调用示例（示意，非正式案例答案）

> 本示例仅说明接口与完整使用流程，素材为虚构短文本，不代表任何正式案例结果。

## 输入（示例）
- `/input/case.json`（示意）：
```json
{"case_id": "demo-case-001", "output_contract": {"answer": "str", "confidence": "number"}}
```
- `/input/task.md`（示意）：请把材料总结为结构化笔记，覆盖研究问题/数据/方法条件/主要发现/局限，并回链原文。
- 材料（示意段落，存为 `/input/material.txt`）：
```
一、引言
本文研究问题是如何提升小样本图像分类精度。

二、方法
数据来自公开数据集共 2000 张。条件为 ResNet-18，学习率 0.001。
3.2 结果
迁移学习组准确率比基线高 2.3 个百分点。
```

## 调用
```bash
python3 scripts/notes.py sectionize --text-file /input/material.txt --out /app/work/sections.json
python3 scripts/notes.py template
python3 scripts/notes.py validate --notes-file /app/work/notes.json --sections-file /app/work/sections.json
python3 scripts/notes.py backlink --text-file /input/material.txt --sections-file /app/work/sections.json --notes-file /app/work/notes.json
python3 scripts/notes.py --self-test
```

## 示意输出（示例）
`notes.json`（示意，仅三条）：
```json
{"notes": [
  {"note_id": "n01", "field": "研究问题",
   "content": "如何提升小样本图像分类精度。",
   "evidence": "研究问题是如何提升小样本图像分类精度",
   "anchor": {"section": "一", "para": 1, "quote": "如何提升小样本图像分类精度", "kind": "paragraph"},
   "confidence": "high", "caveats": []},
  {"note_id": "n02", "field": "数据",
   "content": "公开数据集 2000 张。",
   "evidence": "公开数据集共 2000 张",
   "anchor": {"section": "二", "para": 1, "quote": "公开数据集共 2000 张", "kind": "paragraph"},
   "confidence": "high", "caveats": []},
  {"note_id": "n03", "field": "主要发现",
   "content": "迁移学习组准确率比基线高 2.3 个百分点。",
   "evidence": "准确率比基线高 2.3 个百分点",
   "anchor": {"section": "3.2", "para": 1, "quote": "比基线高 2.3 个百分点", "kind": "paragraph"},
   "confidence": "high", "caveats": []}
]}
```

`backlink` 示意（全部可回链）：
```json
{"ok": true, "total": 3, "resolvable": 3, "results": [{"note_id": "n01", "resolvable": true, "location": "引言 §2 第1段 行2-2", "match": "whitespace-exact"}]}
```

> 注意：正式评测使用平台固定的 3 个案例；本示例仅说明接口与流程，不得冒充正式案例结果。