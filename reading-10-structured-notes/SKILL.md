---
name: structured-literature-notes
description: 把一篇真实论文变成「对得上、留得住、找得回、用得上」的结构化笔记。按论文原有章节切分，用统一字段记录研究问题/数据/方法条件/主要发现/局限，每条笔记带章节+段落锚点并回链原文证据，最终生成符合 Harbor result.json 契约、诚实标注状态/来源/不确定性与修改记录的可复用笔记。
---

# 文献总结与结构化笔记 Skill

## 用途与触发条件
- 用途：把一篇科研论文（或科研材料）转成与原文章节对齐、字段齐备、可回链、可复用的结构化笔记，而不是一段压缩后的通读摘要。
- 触发：任务要求「文献总结 / 结构化笔记 / 论文卡片 / 章节总结 / 知识点提取 / evidence annotation / note-taking」时使用本 Skill。
- 不触发：单纯翻译全文、纯问答、语言润色、格式排版等与本任务无关动作，不要擅自套用本 Skill 的笔记模板。

## 输入（Harbor 运行时契约，执行时固定提供）
- `/input/case.json`：含 `case_id`、任务约束与 `output_contract`（`output_contract` 的每个字段必须原样保留到结果）。
- `/input/task.md`：任务说明、目标字段、是否需要问答/翻译/核验、格式要求。
- `/input/` 下的材料文件：论文原文（PDF/文本，以实际文件为准）。**只读实际文件，不依据标签臆造内容**；PDF 若由平台抽取成文本，必须以实际文本为准。
- 运行目录：中间产物写 `/app/work`，最终交付写 `/app/output`；路径与 Linux 一致，本脚本跨平台。

## 输出（全部写入 /app/output）
- `sections.json`：`sectionize` 生成的章节索引（章节标题、层级、行号、段落列表）。
- `notes.json`：结构化笔记（统一字段 + 章节/段落锚点 + 证据片段）。
- `note_summary.md`：给人读的中文笔记（每节一屏，关键数值与证据定位），可直接复用。
- `result.json`：保留精确 `case_id` 与全部 `output_contract` 字段；含诚实 `status`、`sources`、`uncertainty`、`change_records`，并把 `notes.json`/`sections.json` 的主结果内嵌或引用。
- 中间稿先存 `/app/work`，尽早保存，逐节增量完善，最后再拷贝到 `/app/output`。

## 执行步骤
1. **读输入**：读 `/input/case.json`、`/input/task.md`，提取 `case_id`、`output_contract`、任务要求（字段、语言、问答、核验范围）。
2. **定位材料**：列出 `/input/` 实际文件（排除 `case.json`/`task.md`），读取原文/已抽取文本；缺失、加密、无文本层等情况记入 `uncertainty`，不臆造。
3. **章节对齐**：运行 `scripts/notes.py sectionize` 生成 `sections.json`；自查切出的标题是否与论文原目录一致，明显错切（如把数据行当标题、双栏错序导致的乱序）在 `change_records` 修正并重跑。
4. **字段化记录**：运行 `scripts/notes.py template` 取得字段模板；按五个字段逐节写 `notes.json`，每条都注明 `section`、`para`、`quote`（引原文短句）与 `confidence`。
5. **锚点校验**：运行 `scripts/notes.py validate`，确保每条笔记的章节+段落锚点落在 `sections.json` 内；失败必须修正，不许带着坏锚点交付。
6. **回链检查**：运行 `scripts/notes.py backlink`，确保每条证据片段都能在原文定位到所锚章节/段落；无法定位的标为需人工核对，绝不写成事实。
7. **写输出**：生成 `notes.json`、`note_summary.md`、`result.json`；`status` 取 `ok/partial/failed/error/skipped`，`sources` 记每条关键结论的原文定位，`uncertainty` 写未报告/无法判断/需人工确认项，`change_records` 写切分修正、字段调整、锚点变更等真实修改。
8. **终检**：运行 `scripts/verify_contract.py --input /input/case.json --output /app/output/result.json`，不通过则修正并重跑；再跑 `scripts/notes.py --self-test` 确认脚本可用。

## 统一字段模板（留得住）
每条笔记必须归入下列字段之一，字段取值为 `fields[].label`（中文标签）：
- **研究问题**：论文要回答/解决什么，含目标、假设与立论空白；不把方法或结果写成问题，不替作者补造问题。
- **数据**：样本量、来源、时间范围、类型、单位、训练/验证/测试划分与清洗规则。
- **方法条件**：算法/模型/参数/基线/评价指标/统计口径，以及**让结论成立的前提条件**。
- **主要发现**：核心结果、关键数值、效应量、与基线/消融/对照的变化方向，及对应图/表/公式。
- **局限**：作者承认的限制、外部有效性边界、未报告项与可能影响结论的缺口；未报告项明确标注「未报告」。

笔记条目 schema（`template` 会输出完整定义）：
```json
{
  "note_id": "n01",
  "field": "主要发现",
  "content": "用自己的话概括",
  "evidence": "原文关键句/数值",
  "anchor": {"section": "3", "para": 2, "quote": "原文短句", "kind": "paragraph"},
  "confidence": "high",
  "caveats": []
}
```

## 锚点规范（找得回）
- `section`：章节编号（如 `3`、`2.1`）或 `§索引` 或章节标题，须能唯一解析到 `sections.json`。
- `para`：节内段落序，从 1 起；`quote`：与 `evidence` 对应的原文短句，用于回链；`kind`：`paragraph/figure/table/formula`。
- 图表/公式缺失文本层时，`quote` 可留空并写入 `caveats`，`kind` 标 `figure/table/formula`，判定为「需人工核对」。

## 关键质量规则（对应评分维度）
- **对得上**：笔记骨架按论文自身章节与论证顺序展开（摘要/引言/方法/结果/讨论/结论/局限…），不套通用摘要模板；要在 `sections.json` 体现原文章节，而非自拟标题。
- **留得住**：五个字段尽量全覆盖；尤其保留「让结论成立的前提条件」与「局限/未报告」，不丢失限定强度。
- **找得回**：每条关键笔记带章节+段落锚点并通过 `validate` + `backlink`；只给笼统出处的条目要么补锚点，要么降级为「待核」。
- **用得上**：`notes.json` 结构化可检索、可并排比较；`note_summary.md` 每节一屏可直接复用；关键数值不写错，无法判断的不写成事实。

## 异常处理（必须显式说明，不吞掉）
- **双栏错序/按行抽取**：`sectionize` 会给出警告；改用版面感知解析，或按「左栏先读完再读右栏」人工重排后再切分；不重排时在 `uncertainty` 标注。
- **扫描件/无文本层/乱码**：`sectionize` 检测有效字符占比过低时停止抽取，`status=failed/partial`，说明需 OCR 或原 PDF，不伪造文字。
- **超长文（>200000 字符）**：分节批量生成笔记，`note_summary.md` 标注已覆盖与未覆盖区间，结果标 `partial`。
- **图表/公式缺失**：结论若依赖图/表/公式但文本层无内容，`quote` 留空、`kind` 标 `figure/table/formula`、`confidence=low`，写入 `uncertainty`，交给人工核对。
- **非中文论文**：按原文语言处理（脚本语言无关，中文字段标签仍适用），术语与引文以原文为准；不能硬译术语。
- **无章节标题的材料**：`sectionize` 会退化为单节「全文」，锚点用「全文 + para」仍可定位。
- **输入缺失/损坏**：`status=failed/partial`，在 `uncertainty`/`change_records` 写清原因与可人工接管位置。

## result.json 诚实规则
- `case_id`：与 `/input/case.json` 完全一致，不得加空格或改写。
- `status`：`ok`（全部关键项完成并回链）/`partial`（部分完成或需人工确认）/`failed`（缺材料或缺文本层）/`error`（运行异常）/`skipped`。
- `sources`：list，每条为 `{note_id, section, para, quote, location}`，location 用 `§编号 第N段 行a-b`。
- `uncertainty`：写明未报告、无法判断、需人工核对项；不允许把「无法判断」写成事实。
- `change_records`：list，记录每次切分修正、字段调整、锚点变更、状态变更（谁/何时/为什么要改）。
- 必须原样保留 `output_contract` 的全部字段与 `case_id`，验收器会逐字段核对。

## CLI 命令（与 `notes.py --help` 逐字一致）
```text
notes.py sectionize [-h] --text-file TEXT_FILE [--out OUT]
notes.py template [-h]
notes.py validate [-h] --notes-file NOTES_FILE --sections-file SECTIONS_FILE
notes.py backlink [-h] --text-file TEXT_FILE --sections-file SECTIONS_FILE --notes-file NOTES_FILE
notes.py --self-test
```

实际调用示例（`<材料>` 替换为真实材料路径，运行时为 `/input/...` 下的实际文件）：
```bash
python3 scripts/notes.py sectionize --text-file <材料.txt> --out /app/work/sections.json
python3 scripts/notes.py template
python3 scripts/notes.py validate --notes-file /app/work/notes.json --sections-file /app/work/sections.json
python3 scripts/notes.py backlink --text-file <材料.txt> --sections-file /app/work/sections.json --notes-file /app/work/notes.json
python3 scripts/notes.py --self-test
python3 scripts/verify_contract.py --input /input/case.json --output /app/output/result.json
```

## 预算纪律
- 遵守 64 次模型请求 / 900 秒 / 每响应 16384 tokens；先出诚实草稿（章节骨架 + 五字段骨架 + 锚点），再逐节补证据与回链，尽早保存 `/app/work`。

## 最小调用示例
见 `examples/minimal_example.md`（标注为示意，非正式案例答案）。