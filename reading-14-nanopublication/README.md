# Nanopublication 科研阅读 Skill

围绕「科研阅读：回答问题，也给出依据」的 Harbor Skill。核心主张：**把结论拆成原子断言 + 最小证据绑定 + 可回溯来源 + 可机器读取的结构**，而不是把整段摘要塞进一个字段。

## 架构
- `SKILL.md`：完整工作流、字段字典、受控词表与异常处理（平台由此加载并执行）。
- `scripts/nanopub.py`：零依赖确定性脚手架，负责复合句拆候选、断言/证据/来源记录构建、序列化结构校验与字段字典输出。模型负责理解与判断，脚本负责可复核的确定性部分。
- `scripts/verify_contract.py`：终检 `result.json` 是否满足 `case_id` 与 `output_contract` 的 Harbor 通用契约（已随题提供）。
- `examples/minimal_example.md`：最小输入/调用/示意输出（标明为示例）。

## 依赖
- Python 3 标准库（argparse/json/re/os/sys/shutil），无第三方依赖。离线可用；不 `import tempfile`，不 `import subprocess`。

## 自检（rc=0 且打印 self-test OK）
```bash
python3 scripts/nanopub.py --self-test
python3 scripts/verify_contract.py --self-test
```
Windows 本地无 `python3` 时用 `python` 替代。自检临时目录固定建在脚本同目录 `.self_test_<pid>`，结束用 `shutil.rmtree(..., ignore_errors=True)` 清理，不写系统临时目录。

## 数据流
1. `split`：段落 → 原子断言候选（保留原文 span、句/子句编号）。
2. 人工/模型确认候选，为每条挑选最小证据片段与原文位置。
3. `record`：产出单条 nanopublication（主体/谓词/对象/方向/极性/模态/条件/范围/置信度/依据/证据/来源指针）。
4. `source`：产出来源元数据（论文/作者/年份/版本/DOI/URL）。
5. `validate`：校验断言/证据/来源必备字段与受控词表；`verify_contract.py` 再校验 Harbor 契约。

## 字段与受控词表
```bash
python3 scripts/nanopub.py fields
```
输出 `fields`（nanopublication/evidence/source 字段语义）与 `vocabulary`（direction/polarity/modality/basis/confidence/evidence_kind 受控词表）。

## 适用边界
- 适用：有可定位原文的科研段落做断言拆解、证据绑定、来源回溯与结构化导出；含图表且能定位页码/段落/图表的材料。
- 不适用：无原文可考、扫描版无文本层且无法 OCR、或要求一次性导出整段摘要不做拆分的场景——这些会显式降级为 partial/failed，不编造证据或字段。
- 证据最小充分性、断言粒度最终由模型判定；脚本提供确定性拆分候选与结构保证，不替代理解。