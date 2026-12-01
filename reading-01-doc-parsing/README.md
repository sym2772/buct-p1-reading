# 文献文档解析 Skill（pdf-document-parsing）

围绕「文献文档解析」的 Harbor Skill。核心主张：**逐字提取 + 顺序还原 + 结构拆分 + 证据回指 + 读不出必标注**，而不是输出一段"看起来像全文"的文本。

## 架构
- `SKILL.md`：完整工作流、质量规则与异常处理（平台由此加载并执行）。
- `scripts/parse_doc.py`：零依赖确定性脚手架，负责材料类型判定、按页/行提取、双栏阅读顺序重排、页眉页脚识别、公式/特殊字符片段保留、可核验结构校验。
- `scripts/verify_contract.py`：终检 `result.json` 是否满足 `case_id` 与 `output_contract` 契约（已随题提供，勿改）。
- `examples/minimal_example.md`：示意输入输出（示例，非正式案例答案）。

## 数据流
```
/input/*.pdf|txt|md|tex
   │ discover   发现并判定类型
   ▼
raw.json        逐页逐行文本（缺文字层/加密时标注 unreadable）
   │ blocks     单双栏判定、阅读顺序重排、公式片段保留
   ▼
blocks.json     页码→区块→文本映射
   │ headers    页眉页脚识别与剥离
   ▼
clean.json      去除重复页眉页脚后的结构
   │ verify     可核验性校验（block_id/page/region/text/note 完整）
   ▼
/app/output/parsed_document.json + full_text.md + evidence_index.json
   │ 模型补章节/表格/公式/参考文献/图表判定，回填证据
   ▼
/app/output/result.json    case_id + 全部 output_contract 字段 + status/sources/uncertainty/change_records
```

## 依赖
- Python 3 标准库，**零第三方依赖**，`-B` 运行不产生字节码。
- 运行环境已预装 `pdf-text-tool`、`pdf-render-tool`、`ocr-tool`（按需调用并优雅降级；本脚本自身不依赖它们，纯文本/构造输入即可自检）。
- 外部工具调用使用 `subprocess.run(..., stdout=文件句柄, stderr=DEVNULL)`，不使用 `capture_output=True`。

## 自检
```bash
python3 scripts/parse_doc.py --self-test
python3 scripts/verify_contract.py --self-test
```

自测约束：临时目录建在脚本同目录 `.self_test_<pid>`，`finally` 中 `shutil.rmtree(ignore_errors=True)` 清理；不依赖真实 pdf 工具。

## 关键方法
- **双栏顺序**：有真实坐标时按「跨栏 → 左栏自上而下 → 右栏自上而下」重排；纯文本无坐标时只给双栏风险提示，标 `needs_review`，不硬拆。
- **页眉页脚**：页首/页尾候选行跨页计数 + 页码数字归一（`12`/`13` → `#`），重复出现才认定，正文不混入。
- **公式/特殊字符**：识别 `$...$`、`$$...$$`、`\(...\)`、`\[...\]`、LaTeX 命令、希腊字母/箭头/数学符号/上下标，保留原文片段进入 `verbatim_spans`，校验时逐字找回。
- **读不出**：`U+FFFD` 替换符、空文本、乱码、无文字层、图片型表格都显式标注 `unreadable` 与 `note`。

## 适用边界
- 适用：学术论文 PDF（单栏/双栏、含公式/图表/参考文献）、已有文字层或需 OCR 的扫描件、以及纯文本 txt/md/tex 材料。
- 不适用：完整版面 pixel-perfect 还原、复杂嵌套表格的自动语义理解、公式的科学含义理解；这些按结构元素识别并回指原文，判断不实之处以 `uncertainty` 标注。