---
name: nanopublication
description: 把科研论文段落拆成可独立判断真假的原子断言，为每条断言绑定最小证据片段与原文位置（页码/段落/图/表/公式），记录主体与关系方向、来源元数据（论文/作者/年份/版本/DOI），输出可机器读取的 Nanopublication 结构 result.json；对证据跨图表、冲突、字段缺失、原文无法访问等异常诚实标注，不臆造数据。
---

# Nanopublication 科研阅读 Skill

## 用途与触发条件
- 用途：把一段科研结论（摘要/结果/讨论/图注）加工为结构化的 Nanopublication：若干条各自可独立判断真假的断言，每条绑定最小充分证据片段、原文定位与来源，最终导出 `result.json`。
- 触发：任务要求「拆分断言 / 证据绑定 / 来源回溯 / 结构化导出 / nanopublication / assertion / fact extraction」时使用本 Skill。
- 不触发：纯翻译、纯语言润色、要求一个字段塞进整段摘要的任务，不与本 Skill 混淆。

## 输入（执行时固定提供）
- `/input/case.json`：含 `case_id`、任务约束与 `output_contract`（必须逐字段保留并如实填写）。
- `/input/task.md`：案例任务说明、证据范围、输出字段要求。
- `/input/` 下的材料文件：论文/文本/图注等（以实际文件为准；PDF 解析以实际 PDF 为准，不得用标签臆造文本层）。
- 运行环境已预装 PDF/办公解析与渲染工具；本 Skill 只用 Python 标准库，不额外安装依赖。

## 输出（全部写入 /app/output）
- `nanopublications.json`：原子断言列表（每条含主体/谓词/对象/方向/证据/来源指针）。
- `sources.json`：来源元数据列表（论文、作者、年份、版本、标识符）。
- `result.json`：最终结果，保留 `case_id` 与全部 `output_contract` 字段；含诚实 `status`、`sources`、`uncertainty`、`change_records` 与 `nanopublications`。
- 中间稿先进 `/app/work`，尽早保存，逐条增量完善，最后拷到 `/app/output`。

## 数据模型（字段字典）
- 断言 `nanopublications[]`：`id, text, subject, predicate, object, direction, polarity, modality, condition, scope, confidence, basis, evidence[], source_id`。
- 证据 `evidence[]`：`quote`（最小充分证据片段，逐字摘自原文）、`location`（页码/章节/段落/图/表/公式）、`kind`（direct_quote/indirect）、`page`。
- 来源 `sources[]`：`id, title, authors[], year, venue, version, identifier{doi,url}, note`。
- 受控词表：`direction∈{s_to_o,o_to_s,undirected,existence}`；`polarity∈{positive,negative,unknown}`；`modality∈{factual,conditional,possible,inferred}`；`basis∈{direct_quote,indirect,aggregated,none}`；`confidence∈{high,medium,low,unknown}`。
- 完整字段字典与语义由 `python3 scripts/nanopub.py fields` 输出。

## 执行步骤
1. **读输入**：读 `/input/case.json` 与 `/input/task.md`，提取 `case_id`、`output_contract`、任务边界与证据范围。
2. **发现材料**：列出 `/input/` 实际文件（排除 case.json/task.md），读取材料；缺失/无文本层/无法解析直接记录，不臆造。
3. **拆分候选**：运行 `split`（`--text-file` 指向材料文本，见下方「CLI 命令」）得到复合句的原子断言候选（含原文 span）；模型据此确认/合并/修正为真正「可独立判断真假」的断言，保留条件与限定范围（温度、剂量、样本量、时间点、模型）。
4. **绑定证据与方向**：为每条断言选定最小充分证据片段（逐字摘录），运行 `record` 生成记录；写清主体、谓词/关系、对象与 `direction`（防止 A→B 与 B→A 颠倒）。
5. **记录来源**：运行 `source` 记录论文、作者、年份、版本、DOI/URL；断言用 `source_id` 指向来源，组成可回溯链路。
6. **写产物**：生成 `nanopublications.json`、`sources.json`，再合并成 `result.json`；`status` 取 ok/partial/failed，`sources` 放来源列表，`uncertainty` 写未报告/冲突/需人工确认项，`change_records` 写逐条合并、拆分、修正记录。
7. **双终检**：运行 `python3 scripts/nanopub.py validate --input /app/output/result.json` 校验断言/证据/来源必备字段，再运行 `python3 scripts/verify_contract.py --input /input/case.json --output /app/output/result.json` 校验 Harbor 契约；不通过则修正重跑。

## CLI 命令
```bash
python3 scripts/nanopub.py split --text-file /app/work/material.txt --lang zh
python3 scripts/nanopub.py record --id a1 --text "化合物A在48h的IC50为12.3uM" --subject "化合物A" --predicate "IC50=12.3uM@48h" --object "12.3uM" --direction s_to_o --evidence-quote "IC50 = 12.3 uM (48 h)" --evidence-location "Results 3.2 第2段 Figure 2" --source-id src1
python3 scripts/nanopub.py source --id src1 --title "Example Paper" --authors "Alice; Bob" --year 2020 --doi "10.1000/example"
python3 scripts/nanopub.py validate --input /app/output/result.json
python3 scripts/nanopub.py fields
python3 scripts/nanopub.py --self-test
```
补充可选参数（见 `--help`）：`record` 支持 `--polarity/--modality/--condition/--scope/--confidence/--basis/--evidence-kind/--evidence-page`；`source` 支持 `--venue/--version/--url/--note`；`split` 支持 `--min-chars`。

## 关键质量规则（对应评分维度）
- **拆得细**：把并列、因果、转折复合句拆成单条断言，不做「一整段一个断言」；每条只承载一个主体-关系-对象的可判定命题，条件与限定范围随断言保留。
- **对得上**：证据用「最小充分片段」逐字引用，不整段粘贴；`location` 指明页码/段落/图/表/公式；区分直接引文（direct_quote）与间接推论（indirect），只把直接引文当 fact 依据。
- **追得回**：断言 → 证据 → 来源（论文/作者/年份/版本/DOI）链路完整，第三方能按 `location` 回到原文位置逐条复核；来源去重后统一 `source_id`。
- **读得懂**：输出严格 JSON，字段与受控词表一致，无「人工清洗才能用」；`nanopub.py validate` 与 `verify_contract.py` 双通过才算落盘。

## 异常处理（必须显式说明，不吞掉）
- **证据跨图表**：单条结论依赖多图/多表或多段落时，拆成多条断言或写多条证据，每条证据分别标 `location`；若必须跨越不可约简，在 `uncertainty` 标注「跨图表复合证据」并保留全部位置。
- **断言找不到支撑片段**：不编造证据。把该条降级为 `basis=none` 或移入 `uncertainty.needs_human_review`，`confidence=unknown`，注明找不到的位置。只有原文中出现的才算证据。
- **证据冲突**：同一条断言存在方向相反或数值不一致的证据时，逐条列出冲突证据与各自位置，`status=partial`，在 `uncertainty` 写冲突清单，不擅自「择一」掩盖。
- **字段缺失**（页码/年份/DOI/作者等）：字段留空或置 null 并在 `note`/`uncertainty` 说明缺失；不杜撰 DOI、年份、作者。缺材料导致无法完成时 `status=failed` 或 `partial`，写清可人工接管位置。
- **原文无法访问 / 无文本层（扫描版）**：不臆造文本；记录访问失败/无文本层原因，`status=failed` 或 `partial`，在 `sources[].note` 与 `uncertainty` 中说明，交给人工。

## Harbor 运行时契约
- 实际输入是 `/input/case.json` 与 `/input/task.md`，材料按题面提供；PDF 解析给的是实际 PDF，不是预抽取答案层，必须读实际文件。
- 工作目录 `/app/work`（中间稿、增量草稿），最终结果与可编辑产物放 `/app/output`。
- `result.json` 必须保留 `case_id` 与 `output_contract` 的所有字段，并含诚实 `status`、`sources`、`uncertainty`、`change_records`；部分完成必须写明边界。
- 不虚构缺失软件状态或科学数据；不预制答案/白板，把正式案例当实际输入处理。

## 预算纪律
- 遵守 64 次模型请求 / 900 秒 / 每响应 16384 tokens（含推理）；先拆句再绑定，逐段增量写 `/app/work`，留最终终检与 result.json 写盘余量。

## 最小调用示例
见 `examples/minimal_example.md`（标注为示意，非正式案例答案）。