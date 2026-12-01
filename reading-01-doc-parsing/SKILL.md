---
name: pdf-document-parsing
description: 科研 PDF/文献文档的结构化解析 Skill。发现材料、提取文字、修正双栏阅读顺序、剥离页眉页脚、保留公式与特殊字符原文片段，并把每段/每表/每公式定位到页码与区块；读不出的部分如实标注，绝不靠猜补齐。产出可复核的 result.json（保留 case_id 与全部 output_contract 字段）。
---

# 文献文档解析 Skill（pdf-document-parsing）

## 用途与触发条件
- 用途：把输入 PDF（或 txt/md/tex）解析成可复核的结构化结果：正文逐字文本、章节层级、图表题注、公式与特殊字符、参考文献、页眉页脚/脚注，以及每一条结论的页码/区块定位。
- 触发：任务要求「解析 / 提取 / 阅读 PDF / 还原版面 / 双栏顺序 / 表格结构 / 公式提取 / OCR / 章节识别 / 给出依据」时使用本 Skill。
- 不触发：纯语言润色、纯事实问答、引用新增等与本课题无关动作，不擅自改写或补造原文。

## 运行时输入（执行时固定提供）
- `/input/case.json`：含 `case_id`、任务约束与 `output_contract`（所有字段必须逐字保留回 `result.json`）。
- `/input/task.md`：任务说明、阅读/解析范围、输出字段要求。
- `/input/` 下的材料：**实际 PDF，无预抽取答案层**；也可能附带 txt/md/tex。以 `discover` 发现的真实文件为准，不依据文件名/标签臆造来源。
- 工作目录 `/app/work`：中间草稿尽早落盘，逐页增量完善；最终可编辑产物放 `/app/output`。

## 运行时输出（全部写入 /app/output）
- `result.json`：顶层精确保留 `case_id`（与 `/input/case.json` 一致）与**全部** `output_contract` 字段；同时必含诚实 `status`（ok/partial/failed）、`sources`、`uncertainty`、`change_records`。
- `parsed_document.json`：`blocks`/`headers`/`verify` 产出的逐页结构（页码→区块→文本映射、布局判定、公式片段、读不出标注）。
- `full_text.md`：按正确阅读顺序组织的正文全文（含页码分隔与定位锚点）。
- `evidence_index.json`：关键结论/图表/公式 → 页码/区块/原文片段的证据索引（对应「核得回」）。
- 中间稿先存 `/app/work`，终检通过后拷到 `/app/output`。

## 预装工具与调用策略（按需降级）
- `pdf-text-tool`：首选文字层提取（有文字层的 PDF）。
- `pdf-render-tool`：渲染页面为图片，用于核对版面、定位表格/图、预览可编辑产物。
- `ocr-tool`：无文字层扫描件/图片型 PDF 的兜底识别。
- 降级顺序：`pdf-text-tool` 提取 → 空文本则标记 `no_text_layer` → 转 `pdf-render-tool` 出图 + `ocr-tool` 识别（OCR 结果一律标注 `confidence` 与 `needs_review`，不当作逐字事实）。
- 严禁用「看起来像全文」的段落替代实际提取；任何一次工具输出为空、报错或疑似错位都要在 `uncertainty`/`change_records` 写清。

## 执行步骤
1. **读输入**：读 `/input/case.json` 与 `/input/task.md`，提取 `case_id`、`output_contract`、任务边界与评分所需的证据范围。
2. **发现材料**：`python3 scripts/parse_doc.py discover --input-dir /input`，列出真实材料并判定类型；排除 `case.json`/`task.md`。
3. **提取并按页/行记录**：`python3 scripts/parse_doc.py extract --file <材料> --tool pdf-text-tool --out /app/work/raw.json`；txt/md/tex 直读，PDF 调外部工具，失败时用 `--from-text` 或转 OCR 并如实标注。
4. **板块分析（排得对）**：`python3 scripts/parse_doc.py blocks --doc /app/work/raw.json --out /app/work/blocks.json`；几何坐标可用则跨栏→左栏→右栏重排，无坐标则标注 `needs_review` 双栏风险，绝不硬拆。
5. **页眉页脚（提得全）**：`python3 scripts/parse_doc.py headers --doc /app/work/blocks.json --strip --out /app/work/clean.json`；跨页重复的页眉/页脚（含页码数字归一）识别并剥离，正文不混入页眉页脚。
6. **结构校验（核得回）**：`python3 scripts/parse_doc.py verify --doc /app/work/clean.json`；确保每块有 `page`/`block_id`/`region`，`unreadable=true` 必须带 `note`。
7. **逐页补充判定**：模型在 `parsed_document.json` 基础上补章节层级、表格结构、公式编号、图表题注、参考文献与脚注，每条结论回填页码/区块/原文片段证据。
8. **写产物**：生成 `full_text.md`、`parsed_document.json`、`evidence_index.json`，再写 `result.json`（`status` 取 ok/partial/failed；`sources` 记录页码/区块；`uncertainty` 写无法判断/读不出；`change_records` 记每一次修正）。
9. **终检**：`python3 scripts/verify_contract.py --input /input/case.json --output /app/output/result.json`；`python3 scripts/parse_doc.py verify --doc /app/output/parsed_document.json`；不通过则修正重跑。

## 关键质量规则（对应评分维度）
- **提得全**：正文、图表题注、脚注、参考文献逐字提取；不漏行、不丢段、不把页眉页脚混进正文；页眉页脚单独列出而非删除。
- **排得对**：双栏按原版面输出（跨栏→左栏→右栏，各自自上而下）；跨栏/跨页内容显式标注接续位置；相邻段落不拼接。
- **拆得清**：章节层级、表格行列与单元格归属、公式上下标与希腊字母还原成可继续处理的结构；公式与特殊字符保留原文片段（`verbatim_spans`），不转义改写。
- **核得回**：每段文字、每张表、每个公式都能指回原文页码与区块；读不出的部分标 `unreadable=true` 并写 `note`，绝不靠猜补齐。
- **边界诚实**：未报告、无法判断、材料冲突分别说明；`status` 与 `uncertainty` 如实填写。

## 异常处理（必须显式说明，不吞掉）
- **加密 PDF**：`discover`/`extract` 无法读取时，`status=failed` 或 `partial`，`uncertainty`/`change_records` 写明「加密/口令保护」，提示人工提供解密文件或密码。
- **扫描件/无文字层**：工具输出空文本 → 标记 `no_text_layer`，转 `ocr-tool + pdf-render-tool`，OCR 结果给 `confidence` 与 `needs_review`。
- **图片型表格**：无文字层的表格按图处理，用 `pdf-render-tool` 渲染并定位 `region=figure/table_image`，标 `unreadable` 与人工接管位置，不虚构行列。
- **乱码字体/缺字形**：检测 `U+FFFD`、占位符或明显乱码；保留可读部分，`uncertainty=high`，附「需人工核对」位置。
- **页码错乱**：页眉页脚识别用数字归一跨页比对；若正文页码与 `page` 顺序冲突，按文件物理顺序记录 `page`，同时保留 `page_label` 原文页码，冲突写入 `change_records`。

## 预算纪律
- 遵守 64 次模型请求 / 900 秒 / 每响应 16384 tokens；先写诚实草稿，逐页增量完善，尽早保存 `/app/work` 中间产物。

## 自检
```bash
python3 scripts/parse_doc.py --self-test
python3 scripts/verify_contract.py --self-test
```

## 脚本 CLI（与 `python3 scripts/parse_doc.py --help` 逐字一致）
```bash
python3 scripts/parse_doc.py discover --input-dir DIR
python3 scripts/parse_doc.py extract --file FILE [--out OUT] [--tool pdf-text-tool] [--tool-args ARGS] [--from-text FILE]
python3 scripts/parse_doc.py blocks --doc RAW.json [--out OUT] [--column-split X] [--top-n N]
python3 scripts/parse_doc.py headers --doc BLOCKS.json [--strip] [--out OUT] [--top-n N] [--min-pages M]
python3 scripts/parse_doc.py verify --doc BLOCKS.json [--strict]
python3 scripts/parse_doc.py --self-test
```

## 最小调用示例
见 `examples/minimal_example.md`（标注为示意，非正式案例答案）。