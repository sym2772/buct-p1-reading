# 文献总结与结构化笔记 Skill

围绕「文献总结与结构化笔记」的 Harbor Skill。核心主张：**按论文原文章节切分 + 统一字段记录 + 每条笔记可回链 + 无法判断不写成事实**，产出「对得上、留得住、找得回、用得上」的可复用笔记，而不是一段压缩后的通读摘要。

## 架构
- `SKILL.md`：完整工作流、字段与锚点规范、异常处理、result.json 契约（平台由此加载并执行）。
- `scripts/notes.py`：零依赖确定性脚手架，负责章节切分、字段模板、锚点校验、回链检查。
- `scripts/verify_contract.py`：终检 `result.json` 是否满足 `case_id` 与 `output_contract` 契约（题目预置脚本，未改动）。
- `examples/minimal_example.md`：最小输入/调用/示意输出（示例，非正式案例答案）。

## 数据流
```
/input/case.json + /input/task.md + 论文材料
        │  notes.py sectionize（章节索引）
        ├─ notes.py template（五字段模板 + schema）
        ├─ 模型写 notes.json（研究问题/数据/方法条件/主要发现/局限 + 锚点）
        ├─ notes.py validate（字段 + 章节/段落锚点校验）
        ├─ notes.py backlink（证据回链到原文定位）
        └─ 产出 /app/output/{sections.json, notes.json, note_summary.md, result.json}
```

## 依赖
- Python 3 标准库，无第三方依赖。不需要安装任何包。
- 平台运行环境已预装 scientific-python、pdf-text-tool、office-renderer；本 Skill 只用标准库，PDF 抽取由平台工具完成。

## 自检
在仓库根目录（或目标目录）执行：
```bash
python3 scripts/notes.py --self-test
python3 scripts/verify_contract.py --self-test
```
两者都应打印 `self-test OK` 且退出码为 0。Windows 本地把 `python3` 换成 `python` 即可（如 `python -B scripts/notes.py --self-test`）。

## 字段字典（五字段）
| 字段 | 内容 | 不允许 |
|-|-|-|
| 研究问题 | 论文要回答/解决的问题、目标、假设 | 把方法或结果写成问题 |
| 数据 | 样本量、来源、时间、类型、单位、划分 | 只写「公开数据」不给规模/来源 |
| 方法条件 | 算法/参数/基线/指标、结论成立的前提 | 只写方法名不写条件 |
| 主要发现 | 关键数值、效应量、相对基线的变化方向 | 夸大因果、丢限定 |
| 局限 | 作者承认的限制、未报告项 | 把推测写成作者结论 |

## 锚点格式
`{"section": "<章节编号或§索引>", "para": <节内段落序>, "quote": "<原文短句>", "kind": "paragraph|figure|table|formula"}`。`validate` 保证锚点落在索引内，`backlink` 保证证据能回到原文具体位置。

## 适用边界
- 适用：有文本层的论文/科研材料的结构化总结、章节摘要、论文卡片、证据回链笔记；中英文学术文本均可（字段标签中文，内容按原文语言）。
- 不适用：纯全文翻译、语言润色、事实核查而不做结构化笔记；图表/公式无文本层、扫描件无 OCR 时的内容抽取（会显式报告失败/需人工接管，不伪造）。
- 局限：章节切分与双栏错序检测是启发式；`validate`/`backlink` 只做确定性可核对的部分，语义判断由模型完成并写入 `uncertainty`。

## 维护信息
- 版本：v1（2026-12，零依赖款）。
- 修改脚本后务必先跑 `notes.py --self-test`，再跑 `verify_contract.py --self-test`；SKILL.md 中的 CLI 命令须与 `notes.py --help` 保持一致。