# 文献知识图谱构建 Skill（literature-knowledge-graph）

围绕「文献知识图谱构建」的 Harbor Skill。核心主张：**只抽取原文真实出现的实体与关系 + 每条节点/边绑定可回查证据 + 受控 schema 与保守别名归一 + 可真实执行的图谱查询**，而不是把模型常识补全的概念写进图谱。

## 架构
- `SKILL.md`：完整工作流、Harbor 运行时契约、输入修订约束与质量规则（平台由此加载并执行）。
- `scripts/kg.py`：零依赖确定性脚手架，负责受控 schema、别名/缩写/大小写归一、每条边绑定 `source_id + paragraph_id + 原文短引`、图 JSON 导出与校验、至少 3 个查询模板。
- `scripts/verify_contract.py`：终检 `result.json` 是否满足 `case_id` 与 `output_contract` 契约。
- `examples/minimal_example.md`：最小输入输出示例（标注为示意，非正式案例答案）。

## 依赖
- Python 3 标准库，无第三方依赖；不需要联网、不需要安装额外包。
- 运行方式：`python scripts/kg.py …`（Python 3.7+，Windows/Linux 均可）。

## 快速自检
```bash
python scripts/kg.py --self-test
python scripts/verify_contract.py --self-test
```
两者均应退出码 0，最后一行输出 `self-test OK`。自测使用脚本同目录 `.self_test_<pid>`，退出时自动清理，不使用系统临时目录，不联网。

## 数据模型（简版）
- **受控实体类型**：`researcher` / `material` / `method` / `task` / `metric` / `finding` / `condition` / `concept`。
- **受控关系类型**（方向 `from --rel--> to`）：`uses` / `measures` / `compares` / `outperforms` / `supports` / `contradicts` / `part_of` / `same_as` / `reports`。
- **证据字段**：每个节点 alias 与每条边必须带 `source_id`（论文级，来自 corpus-manifest.json）、`paragraph_id`（组织方 JATS 段落 ID，不是 PDF 页码）、`quote`（原文短引）；证据强度 `high`/`medium`/`low`/`co_occurrence`。

## 核心设计决策
1. **证据位置用 JATS 段落 ID**：本包无 PDF 页码，绝不把自建「第 1 页」当作原 PDF 页。
2. **同篇多格式不构成跨篇证据**：primary-material.json 与 material.json 若同指一篇论文，映射为同一论文级 `source_id`；`same_as` 跨篇对齐必须落在两篇不同论文级 source_id 上，并记录 `merge_basis`。
3. **保守归一不强行合并**：`kg.py canonicalize` 只做大小写、标点、连字符、希腊字母、缩写展开候选与受控别名表的确定性归一，给 `merge_candidates`/`needs_basis`；真正的合并由 `same_as` 边 + `merge_basis` 完成，同名冲突保留为不同节点。
4. **不跨论文合成数值**：条件、样本量、剂量、p 值等数值只挂在各自论文的节点/边上，不合成一个跨篇结论。

## 适用边界
- 适用：两篇或多篇许可可再分发的论文文本；围绕明确科研主题做实体/关系抽取、证据绑定、跨篇对齐与图谱查询、增量更新。
- 不适用：无原文可回溯的二手转述当直接证据；图像像素/补充附件/底层临床数据未提供时的数值推断；把不同实验的样本/条件/数值合成一个结论。

## 失败处理
- 输入材料缺失或无法解析：`status=failed/partial`，在 `uncertainty`/`change_records` 中写清可人工接管位置。
- 查询无结果/不可达：结果含 `undetermined`，显式说明图谱目前无法确定的关系，不编造。