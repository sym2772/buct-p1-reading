# 文献翻译 Skill

围绕「文献翻译」的 Harbor Skill。核心主张：**术语表锁定 + 段号对齐 + 保护片段不变式核验**，逐段可指回原文，而不是只给大意或改写。

## 架构
- `SKILL.md`：完整工作流、质量规则与异常处理（平台由此加载并执行）。
- `scripts/translate.py`：零依赖确定性脚手架，负责术语候选抽取、段落/句子切分、保护片段抽取、双语段落对齐、翻译后不变式检查。
- `scripts/verify_contract.py`：终检 `result.json` 是否满足 `case_id` 与 `output_contract` 契约。
- `examples/minimal_example.md`：示意输入输出（示例，非正式案例答案）。

## 依赖
- Python 3 标准库，无第三方依赖；不联网、不装包。
- `translate.py` 只处理 UTF-8 纯文本；PDF 需先经文字层提取（环境已预装 pdf-text-tool），纯扫描页/图片公式按异常处理交给 OCR/人工。

## 自检
```bash
python3 scripts/translate.py --self-test
python3 scripts/verify_contract.py --self-test
```
两者均应输出 `self-test OK` 且退出码为 0。

## CLI 一览
```bash
python3 scripts/translate.py terms --text-file <file>
python3 scripts/translate.py split --text-file <file>
python3 scripts/translate.py protect --text-file <file>
python3 scripts/translate.py align --source-file <src> --target-file <tgt>
python3 scripts/translate.py check --source-file <src> --target-file <tgt>
python3 scripts/translate.py --self-test
```

## 适用边界
- 适用：已有可用文字层的科研文献（正文、摘要、图注、参考文献题录）逐段双语翻译；源/目标语言任选，脚本方向无关。
- 不适用：纯扫描件或图片公式（需 OCR/人工）、术语无据定名（应标 `needs_human_review`）、跨语言重新生成而非逐段翻译；本脚本不解析 PDF 二进制，也不代替模型做翻译。
- 自动化与人工分工：脚本保证「抽取、切分、对齐、核验」确定可重复；术语定名与译文本身由模型完成，未决项显式回写 `result.json`。