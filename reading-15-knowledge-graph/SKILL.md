---
name: literature-knowledge-graph
description: 围绕一个明确科研主题，把两篇真实论文文本构建为「带原文证据、可查询、可增量更新」的文献知识图谱。只抽取原文真实出现的实体与关系，每条节点/边绑定独立 source_id + JATS paragraph_id + 原文短引；用受控 schema 与别名归一做跨篇对齐，但绝不把不同论文的条件/样本/数值合成一个结论；输出满足 Harbor result.json 契约的结构化结果与至少 3 个真实查询。
---

# 文献知识图谱构建 Skill

## 用途与触发条件
- 用途：把多篇科研论文（本案例固定两篇）构建为一张可查询的文献知识图谱，覆盖实体抽取、关系抽取、别名归一与跨篇对齐、证据绑定、图谱导出、关系查询与增量更新，并回答真实科研查询。
- 触发：任务属于「文献知识图谱构建 / knowledge graph / 实体关系抽取 / 证据绑定 / 跨篇对齐 / 图谱查询」时使用本 Skill。
- 不触发：纯问答、整段翻译润色、文案生成等与本任务无关的动作，不要改用图流程硬套。

## Harbor 运行时契约（必须遵守）
- **输入**：`/input/case.json`（内含 `case_id` 与 `output_contract`，`output_contract` 的每个字段必须原样保留进 `result.json`）；`/input/task.md`（任务说明）；`/input/` 下的材料文件。
- 材料文件为真实论文文本。本案例常见：`corpus-manifest.json`（各论文 source_id、DOI、作者、来源哈希、许可证）、`material.json`（两篇正文段落汇总索引）、`primary-material.json`（第一篇/原论文）、`secondary-material.json`（第二篇/新增论文）、可能还有 `secondary-publisher.xml`（第二篇线性化原文，供核对行内公式与上下标）。
- **工作区**：中间产物（草稿图、抽取笔记、候选对齐表）先写 `/app/work`，尽早保存、逐段增量完善；最终产物再落 `/app/output`。
- **输出**：`/app/output/result.json` 必须含 `case_id` 与 `output_contract` 全部字段，并含诚实 `status`（`ok`/`partial`/`error`/`failed`/`pending`/`skipped`）、`sources`（list）、`uncertainty`（非空）、`change_records`（list）。另交付 `graph.json`（图谱）与 `queries.json`（实际执行的查询及证据子图）。
- **预算**：64 次模型请求 / 900 秒 / 每响应 16384 tokens。先写诚实草稿再增量完善，不追求面面俱到而牺牲可核验性。

## 输入修订要点（本题关键约束）
1. **两篇论文是两篇**：corpus-manifest.json 列出各自的 DOI/作者/来源哈希/许可证；根 DOI/title/authors 只属于第一篇，不得套到第二篇。
2. **位置是 JATS 段落 ID，不是 PDF 页码**：每个实质节点/边用独立论文 `source_id`、`paragraph_id` 与原文短引绑定证据；本包无 PDF 页码，绝不把自建「第 1 页」称作原 PDF 页。
3. **跨篇证据规则**：同篇多种文件格式（如 primary-material.json 与 material.json 都描述第一篇）不算跨篇证据；`same_as` 跨篇对齐必须锚定到两篇**不同论文级 source_id**，并给出合并依据（merge_basis）。
4. **不得跨论文合并条件/样本/数值**：相同通用方法/材料术语，不代表两篇使用了相同物理样品、模型实例、数据集或实验条件；不把不同论文的样本量、剂量、p 值、疗效等合成一个结论。
5. **不强迫合并、不臆造**：别名/缩写按原文在文中定义（如 “Western blot (WB)”）或明确依据才合并；同名冲突保留为不同节点并记录；未报告、源内冲突明确保留在 `uncertainty`/`conflicts`。
6. **只读原文、不推断**：正文行内公式/上下标已线性化，以原文线性化字符串为准（可对照 secondary-publisher.xml）；不提供图像像素、补充附件、底层临床/实验数据，不得推断其中数值。

## 执行步骤
1. **读输入**：读 `/input/case.json`、`/input/task.md`，记录 `case_id`、`output_contract` 与任务边界。
2. **建论文映射**：读 `corpus-manifest.json`，把每个文件标识映射到论文级 `source_id`（优先用 DOI/论文 ID；同论文多文件共享同一论文级 source_id）。确认「第一篇/第二篇」分别对应哪些文件。
3. **读材料定位**：用 `material.json` 作为段落索引，回 `primary-material.json` / `secondary-material.json` 读取每篇正文；逐段记录每个实体/关系的 `paragraph_id`（JATS ID）、`source_id`、`quote`（原文短引，原样摘录）。原文证据优先于任何标签/摘要。
4. **跑脚手架 schema**：`python scripts/kg.py schema` 得到受控实体类型、关系类型、证据字段与证据强度，抽取时只使用受控类型。
5. **实体抽取（抽得准）**：只抽取原文真实出现的对象与发现，标注 `type`（researcher/material/method/task/metric/finding/condition/concept）；每个节点挂 1..n 条 `aliases` 证据（含 `source_id`/`paragraph_id`/`quote`）。区分作者自述与他人转述（转述/综述改写标 `strength=co_occurrence`，不作为直接结论）。
6. **别名归一（对得齐）**：对节点 label 跑 `python scripts/kg.py canonicalize --text "<label>"` 得到 `key`/`acro`；只有 key 相同、acro 展开匹配或文中明确定义/受控别名表才并作同一对象；无法依据的只标为 `merge_candidates`/`needs_basis`，不强行合并。同名但确属不同对象→`same_name_conflict`，保留两个节点。
7. **关系抽取（连得对）**：只建原文有直接证据的关系，使用受控 `rel`（uses/measures/compares/outperforms/supports/contradicts/part_of/same_as/reports），方向为 `from --rel--> to`，按原文写清方向与条件（`condition`、`negated`）；共现、综述转述、推测不写成直接证据，强度标 `co_occurrence`/`low`。
8. **构建与导出**：把草稿图写成 `graph.json`，运行 `python scripts/kg.py build --graph graph.json --manifest corpus-manifest.json --out graph.json` 做校验、归一、聚类候选、跨篇候选检测并导出可读图谱；校验报错逐条修正。
9. **执行查询**：至少运行 3 个查询模板（如 neighbors / nodes_by_type / paragraph / relation / path），把每个查询的结果子图 + 支撑证据写进 `queries.json`；无法确定的关系在结果里显式标注 `undetermined`。
10. **写 result.json 与终检**：聚合 `case_id` + `output_contract` 全字段 + 图谱摘要 + `status` + `sources`（各节点/边的 `source_id`/`paragraph_id`/`quote`）+ `uncertainty`（未报告/冲突/需人工项）+ `change_records`（新增、合并、冲突处置）。运行：
    `python scripts/verify_contract.py --input /input/case.json --output /app/output/result.json`，不通过则修正重跑。

## 命令行接口（与 `python scripts/kg.py --help` 逐字一致）
```text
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
```

## 关键质量规则（对应评分维度）
- **抽得准**：节点必须能在原文段落找到出处短引；不确定是「常识补全」的对象不建节点，或标 `uncertainty=high` 且不写为事实。
- **连得对**：关系类型、方向和适用条件与原文一致；比较/优于要有直接比较证据，支持/矛盾要有原文主张，共现与转述不冒充直接证据。
- **对得齐**：别名/缩写/大小写/笔误用 canonical key + acro 归一；跨篇同义合并必须写 `merge_basis`，不同对象与同名冲突绝不合并。
- **查得到、回得去**：图谱能回答真实查询；每个节点与每条边都能回到 `source_id` + `paragraph_id` + `quote`。
- **结果诚实**：不臆造不存在的软件状态或科学数据；`status` 如实取 ok/partial/failed，`sources`/`uncertainty`/`change_records` 齐备。

## 异常处理（显式说明，不吞掉）
- 材料缺失/损坏：`status=failed` 或 `partial`，`uncertainty` 写清缺失文件与可人工接管位置。
- PDF/XML 无法解析、段落到不了原文：保留已解析部分，标注受影响节点/边，不编造定位。
- 实体同名/缩写无据：列 `merge_candidates`，标 `needs_basis`，不自动合并。
- 关系证据冲突：两条边并存并记 `contradicts` 关系 + `change_records`，不悄悄删除任何一方。
- 查询无结果/不可达：显式返回 `undetermined`，说明「图谱目前无法确定该关系」。

## 最小调用示例
见 `examples/minimal_example.md`（标注为示意，非正式案例答案）。

## 其他资源
- `scripts/kg.py`：零依赖确定性脚手架（schema/归一/证据/导出/查询/自测）。
- `scripts/verify_contract.py`：Harbor result.json 通用契约验收器。
- 自检：`python scripts/kg.py --self-test` 与 `python scripts/verify_contract.py --self-test` 均应 rc=0 且输出 `self-test OK`。