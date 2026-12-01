---
name: literature-translation
description: 把真实科研文献翻译为可核验的双语对照结果。先抽取并锁定术语表，按段落/句子切分并生成段号，保护公式、数字单位、图表编号与文献引用标记，逐段翻译后回填并做不变式检查，产出双语段落对齐、术语表与可指回原文的 result.json。
---

# 文献翻译 Skill

## 用途与触发条件
- 用途：把一篇真实科研文献（论文正文、摘要、图表题注、参考文献题录或明确段落区间）翻译为目标语言，输出可复核的**双语对照**结果，而不是只给大意或改写。
- 触发：任务要求「翻译 / translate / 文献翻译 / 术语表翻译 / 双语对照 / 段落对齐 / 译文核验」时使用本 Skill。
- 不触发：纯文献问答、事实核查、摘要改写、文献检索等与逐段翻译无关的动作。

## 输入（执行时固定提供）
- `/input/case.json`：含 `case_id` 与 `output_contract`（`result.json` 必须逐字段保留，`case_id` 必须精确一致）。
- `/input/task.md`：任务说明、源语言/目标语言、翻译范围（全文或段落区间）、术语与格式要求。
- `/input/` 下的实际材料：正文/图表/参考文献（PDF 或已提取的 .txt/.md/.tex，以实际文件为准）。**只读实际文件内容，不按文件夹标签臆测原文。**
- 运行环境已预装：scientific-python、pdf-text-tool、office-renderer；本 Skill 只用 Python 标准库，不额外装依赖。

## 输出（全部写入 /app/output）
- `translation.md`：双语对照译文，逐段带段号（`p1`/`p2`…）与句子号（`p1s1`…），原文段落与译文段落一一对应。
- `alignment.json`：双语段落对齐记录（来源段号、目标段号、状态），保证不漏段、不重段、不错位。
- `term_table.json`：术语表（源术语 ↔ 统一译名、领域、首次出现定位、`locked`、`needs_human_review`）。
- `invariants.json`：保护片段清单与翻译后不变式检查结果（数字单位/公式/图表编号/文献编号/引用标记）。
- `result.json`：保留**精确 `case_id`** 与**全部 `output_contract` 字段**；含诚实 `status`、`sources`、`uncertainty`、`change_records`。
- 中间稿先存 `/app/work`，尽早保存、逐段增量完善，最后拷到 `/app/output`。

## 执行步骤
1. **读输入**：读 `/input/case.json` 与 `/input/task.md`，提取 `case_id`、`output_contract`、源语言/目标语言与翻译范围；列出 `/input/` 实际材料文件。
2. **取文字层**：若材料是 PDF，先用环境内 PDF 文本工具把文字层提取到 `/app/work/text.txt`；扫描页/图片页无文字层时按「异常处理」记录，不凭图猜字。
3. **切分与定位**：运行 `python3 scripts/translate.py split --text-file /app/work/text.txt`，为每段生成 `pN`、每句生成 `pNsM`；模型按语义校正分段边界，但段号必须与原文一一对应。
4. **术语抽取与锁定**：运行 `python3 scripts/translate.py terms --text-file /app/work/text.txt` 得到缩写、完整形式+缩写、中文+英文、引号术语候选；由模型定名并写死为 `term_table.json`（`locked=true`）。此后标题、摘要、正文、图注、结论的同一术语必须使用同一译名。
5. **抽取保护片段**：运行 `python3 scripts/translate.py protect --text-file /app/work/text.txt`，列出必须保持不变的公式、数字+单位、图表编号、文献编号与引用标记；翻译中这些片段不得改写，只能原样回填。
6. **逐段翻译与对齐**：携带术语表、保护片段与已译上文逐段翻译，生成 `/app/output/translation.md`；运行 `python3 scripts/translate.py align --source-file /app/work/text.txt --target-file /app/output/translation.md` 生成 `alignment.json`，核对无漏段/多段/错位。
7. **不变式终检**：运行 `python3 scripts/translate.py check --source-file /app/work/text.txt --target-file /app/output/translation.md`；任何 issue 都回到原文确认并修正，或写入 `uncertainty`；最后运行 `python3 scripts/verify_contract.py --input /input/case.json --output /app/output/result.json`，不通过则修正并重跑。

## 关键质量规则（对应评分维度）
- **术语稳**：术语表锁定后全篇强制同一译名；缩写首次出现给全称；标题/摘要/正文/图注/结论口径一致（对应术语一致率）。
- **段落全**：长文跨页、跨栏、跨章节不漏段、不重复、不错位；`alignment.json` 是逐段 1:1 的证据（对应长文完整率）。
- **关系准**：指代对象、否定与限定、因果/让步关系逐句保持；数字单位、公式、图表编号、文献引用标记经 `protect`→`check` 双重核验（对应事实准确率）。
- **可核验**：每段译文带原文段号/句子号，术语表带首次出现定位，`sources` 指回原文；译不准的地方显式标注而不是含混处理。

## 异常处理（必须显式说明，不吞掉）
- 扫描件无文字层 / 公式、表格为图片：`status=partial`，`uncertainty` 写明页码与「文字层缺失，需 OCR/人工」；不凭图臆造公式或数据。
- 原文残缺 / 段落缺失 / 图表引用悬空：标注缺段与可人工接管位置，`change_records` 记录原因。
- 语言混杂（中英日混排、公式与引用混杂）：保留全部保护片段，混杂部分按原语言位置标注 `needs_human_review`。
- 术语无标准译名 / 同术语多义：术语表写 `locked=false` 且 `needs_human_review=true`，不自行拍板。
- 超长输入 / 接近预算：先译给定区间，分段分批保存，`status=partial`，写清已覆盖与未覆盖段号。

## 最小调用示例
见 `examples/minimal_example.md`（标注「示意，非正式案例答案」）。

## 预算纪律
- 遵守 64 次模型请求 / 900 秒 / 每响应 16384 tokens；术语表与保护片段由脚本一次性产出，模型请求只用于定名、翻译、校对与回查，不重复全文扫描。