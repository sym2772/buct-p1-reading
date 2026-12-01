#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖文献结构化笔记脚手架。

把「文献总结与结构化笔记」中可由机器确定性完成的动作做成脚本，模型负责真正的
阅读、抽取与判断，脚本负责可复核的确定性部分：

  1) sectionize  按论文章节标题切分材料，生成 sections.json（章节 + 段落 + 行号索引）；
  2) template    输出统一字段模板（研究问题/数据/方法条件/主要发现/局限）与笔记 schema；
  3) validate    校验 notes.json 的字段与「章节 + 段落」锚点是否落在 sections.json 内；
  4) backlink    回链检查：每条笔记的锚点证据片段能否在原文中定位到对应章节/段落。

用法（与 SKILL.md 保持一致）：
  python scripts/notes.py sectionize --text-file TEXT_FILE [--out OUT]
  python scripts/notes.py template
  python scripts/notes.py validate --notes-file NOTES_FILE --sections-file SECTIONS_FILE
  python scripts/notes.py backlink --text-file TEXT_FILE --sections-file SECTIONS_FILE --notes-file NOTES_FILE
  python scripts/notes.py --self-test

退出码：0 通过；1 校验未通过；2 参数或文件错误。
"""
import argparse
import json
import os
import re
import sys

# ---------------------------------------------------------------------------
# 常量与正则
# ---------------------------------------------------------------------------

_HEADING_KEYWORDS = {
    "摘要": 1, "abstract": 1, "关键词": 1, "keywords": 1,
    "引言": 1, "绪论": 1, "前言": 1, "背景": 1, "introduction": 1, "background": 1,
    "相关工作": 1, "相关研究": 1, "相关文献": 1, "related work": 1,
    "材料与方法": 1, "资料与方法": 1, "数据与方法": 1, "方法": 1,
    "实验部分": 1, "实验": 1, "研究设计": 1, "研究设置": 1,
    "methods": 1, "method": 1, "materials and methods": 1,
    "结果": 1, "结果与分析": 1, "结果与讨论": 1, "results": 1, "experiments": 1,
    "讨论": 1, "discussion": 1,
    "结论": 1, "结论与展望": 1, "总结": 1, "conclusion": 1, "conclusions": 1,
    "局限性": 1, "局限与展望": 1, "limitations": 1,
    "参考文献": 1, "references": 1,
    "致谢": 1, "acknowledgements": 1, "acknowledgments": 1,
    "附录": 1, "appendix": 1,
    "材料": 1, "数据": 1, "data": 1, "模型": 1, "算法": 1,
}

_TEMPLATE = [
    {
        "label": "研究问题",
        "key": "research_question",
        "purpose": "记录论文要回答或解决的问题、研究目标、假设与立论空白。",
        "must_have": ["作者明确提出的问题/目标", "若提出假设应逐条记录", "指向引言/问题段的原文位置"],
        "must_not": ["把方法或结果写成问题", "代替作者补造其未提出的问题"],
        "anchor_rule": "锚到摘要的目标句或引言提出问题的段落",
    },
    {
        "label": "数据",
        "key": "data",
        "purpose": "记录数据/语料/样本的规模、来源、时间范围、类型、单位与预处理方式。",
        "must_have": ["样本量与分组", "数据来源与采集/筛选条件", "关键变量与单位", "处理前的清洗/划分规则"],
        "must_not": ["只写『使用了公开数据』而不写来源和规模", "混淆训练集/验证集/测试集"],
        "anchor_rule": "锚到方法与实验段首次出现数据的地方",
    },
    {
        "label": "方法条件",
        "key": "methods_conditions",
        "purpose": "记录让结论成立的实验/方法条件：算法、模型、参数、基线、评价指标、环境与限定前提。",
        "must_have": ["关键参数与设置", "对照组/基线", "评价指标与显著性标准", "结论成立所依赖的前提条件"],
        "must_not": ["只写方法名不写条件", "把『显著』写成与统计口径无关的力度词"],
        "anchor_rule": "锚到方法、实验设置或图表脚注中写明条件的段落",
    },
    {
        "label": "主要发现",
        "key": "main_findings",
        "purpose": "记录核心结果、关键数值、方向性结论及其与假设/基线的关系。",
        "must_have": ["关键数值或效应量", "相对基线/消融/对照的变化方向", "对应图表或公式位置"],
        "must_not": ["泛化事实或夸大因果", "遗漏『该结果仅在何条件下成立』的限定"],
        "anchor_rule": "锚到结果段、图/表及其说明文字",
    },
    {
        "label": "局限",
        "key": "limitations",
        "purpose": "记录作者承认的限制、外部有效性边界、未报告项与可能影响结论的缺口。",
        "must_have": ["作者明确提到的局限", "未报告/无法判断的项（标记为未报告）", "与结论强度的关系"],
        "must_not": ["把评审者的推测写成作者结论", "非材料所述内容当作事实"],
        "anchor_rule": "锚到讨论/局限段；『未报告』项锚到『应为空但材料未出现』的判定位置",
    },
]

_FIELD_LABELS = [f["label"] for f in _TEMPLATE]
_FIELD_KEYS = {f["key"]: f["label"] for f in _TEMPLATE}
_CONFIDENCE = {"high", "medium", "low"}

_SENT_END = "。！？；!?;"
_CJK = re.compile(r"[\u4e00-\u9fff]")
_LATIN = re.compile(r"[A-Za-z]")
_CJK_NUM = "一二三四五六七八九十百零〇"


# ---------------------------------------------------------------------------
# 文本工具
# ---------------------------------------------------------------------------

def _norm_ws(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _norm_nospace(s):
    return re.sub(r"\s+", "", s or "")


def _match_heading(line):
    """识别一行是否为章节标题。返回 (level, number, title) 或 None。"""
    s = line.strip()
    if not s or len(s) > 120:
        return None
    if s[-1] in _SENT_END + "，,：:":
        return None

    lower = s.lower()

    # 1) 第X章/节/部分
    m = re.match(r"^第\s*([%s0-9]+)\s*[章节部分]\s*[、.．:：]?\s*(.{0,90}?)\s*$" % _CJK_NUM, s)
    if m and _valid_title(m.group(2).strip() or (m.group(1) + "章")):
        return 1, m.group(1), (m.group(2).strip() or s)

    # 2) 阿拉伯数字编号：1 / 2.1 / 2.1.1 等（分隔符后允许无空格，如「1、引言」）
    m = re.match(r"^(\d{1,2}(?:\.\d+){0,2})\s*[、.．]?\s*(\S.{0,90}?)\s*$", s)
    if m:
        number = m.group(1)
        title = m.group(2).strip()
        if _valid_title(title, require_cap=True) and (len(number) <= 4 or "." not in number):
            return number.count(".") + 1, number, title

    # 3) 中文序号：一、二、　（一）（二）　等（分隔符后允许无空格，如「一、引言」）
    m = re.match(r"^[（(]?([%s]+)[）)]?\s*[、.．:：]\s*(\S.{0,90}?)\s*$" % _CJK_NUM, s)
    if m and _valid_title(m.group(2).strip()):
        return 1, m.group(1), m.group(2).strip()

    # 4) 关键词标题（整行等于关键词，或关键词后跟冒号 + 短标题）
    keyword = lower.rstrip("：:").strip()
    if keyword in _HEADING_KEYWORDS:
        return _HEADING_KEYWORDS[keyword], "", keyword
    for kw, lvl in _HEADING_KEYWORDS.items():
        if lower.startswith(kw + ":") or lower.startswith(kw + "："):
            tail = s[len(kw):].lstrip("：:").strip()
            if not tail or _valid_title(tail):
                return lvl, "", (tail or kw)
    return None


def _valid_title(t, require_cap=False):
    t = t.strip()
    if not t or len(t) > 100:
        return False
    if t[0] in "（([的与和及或等":
        return False
    if t[-1] in _SENT_END + "，,：:":
        return False
    if _CJK.search(t):
        return len(t) >= 2
    words = re.findall(r"[A-Za-z]+", t)
    if not words:
        return False
    if require_cap:
        return len(t) >= 3 and words[0][0].isupper()
    return len(t) >= 3


def _is_heading_boundary(lines, i):
    """标题通常出现在段落边界的行首：文档开头、空行之后，或上一行以句末标点结束。"""
    if i == 0:
        return True
    prev = lines[i - 1].strip() if 0 <= i - 1 < len(lines) else ""
    if not prev:
        return True
    if prev[-1] in _SENT_END:
        return True
    return False


def _build_paragraphs(lines, start, end):
    """在 [start, end]（0-based，含端点）内按空行切段落，返回 1-based 段落列表。"""
    paragraphs = []
    buf = []

    def flush():
        if buf:
            paragraphs.append({
                "para": len(paragraphs) + 1,
                "start_line": buf[0][0],
                "end_line": buf[-1][0],
                "lines": [idx for idx, _ in buf],
                "text": "\n".join(t for _, t in buf),
            })
            buf[:] = []

    for i in range(start, end + 1):
        t = lines[i].strip()
        if not t:
            flush()
        else:
            buf.append((i + 1, t))
    flush()
    return paragraphs


def _detect_warnings(text, lines):
    warnings = []
    total = len(text)
    if total == 0:
        warnings.append("材料为空：可能是未提取到文本层，需结合原 PDF/OCR 人工接管。")
        return warnings

    letters = len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text))
    if letters / total < 0.25:
        warnings.append("有效字符占比低于 25%，疑似扫描件/乱码/图档 PDF，请改用 OCR 或有文本层的版本。")

    cjk = len(_CJK.findall(text))
    latin = len(_LATIN.findall(text))
    if latin > 50 and cjk / max(1, total) < 0.05:
        warnings.append("主要语言非中文（拉丁字符占比高）：按原文语言处理，中文字段标签仍适用，术语/引文以原文为准。")

    if total > 200000:
        warnings.append("超长文本（>200000 字符）：分批生成笔记，并在 result.json 中标注段号与未覆盖区间。")

    # 双栏错序/按行抽取启发式：连续多行短行且不以句末标点结尾
    run = 0
    best = 0
    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s:
            run = 0
            continue
        if _match_heading(s) and _is_heading_boundary(lines, i):
            run = 0
            continue
        if len(s) < 60 and len(s) >= 2 and s[-1] not in _SENT_END + ".。":
            run += 1
        else:
            run = 0
        best = max(best, run)
    if best >= 6:
        warnings.append("疑似双栏错序/按行抽取：连续 %d 行短行未以句末标点结束；请按列阅读或改用版面感知解析后重建段落。" % best)

    return warnings


# ---------------------------------------------------------------------------
# 核心命令
# ---------------------------------------------------------------------------

def sectionize_text(text):
    """切分原文，返回 sections 结构。"""
    lines = text.splitlines()
    cjk = len(_CJK.findall(text))
    latin = len(_LATIN.findall(text))
    if cjk > latin:
        lang = "zh"
    elif latin > cjk:
        lang = "en"
    elif cjk == 0 and latin == 0:
        lang = "unknown"
    else:
        lang = "mixed"

    meta = {
        "char_count": len(text),
        "line_count": len(lines),
        "cjk_chars": cjk,
        "latin_chars": latin,
        "language_hint": lang,
    }
    warnings = _detect_warnings(text, lines)

    headings = []
    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s:
            continue
        m = _match_heading(s)
        if m and _is_heading_boundary(lines, i):
            headings.append((i, m))

    sections = []
    if not headings:
        # 无章节标题：给一整节「全文」，让锚点仍可定位段落。
        paragraphs = _build_paragraphs(lines, 0, max(0, len(lines) - 1))
        if paragraphs:
            sections.append({
                "index": 1, "level": 1, "number": "", "key": "全文",
                "title": "全文", "heading_text": paragraphs[0]["text"][:60],
                "heading_line": paragraphs[0]["start_line"],
                "body_start_line": paragraphs[0]["start_line"],
                "body_end_line": paragraphs[-1]["end_line"],
                "para_count": len(paragraphs),
                "paragraphs": paragraphs,
            })
    else:
        for k, (hi, hinfo) in enumerate(headings):
            level, number, title = hinfo
            body_start = hi + 1
            body_end = headings[k + 1][0] - 1 if k + 1 < len(headings) else len(lines) - 1
            paragraphs = _build_paragraphs(lines, body_start, body_end)
            sections.append({
                "index": k + 1,
                "level": level,
                "number": number,
                "key": number or (title or ""),
                "title": title,
                "heading_text": lines[hi].strip(),
                "heading_line": hi + 1,
                "body_start_line": body_start + 1,
                "body_end_line": body_end + 1,
                "para_count": len(paragraphs),
                "paragraphs": paragraphs,
            })

    return {"meta": meta, "warnings": warnings, "sections": sections}


def template_payload():
    return {
        "fields": _TEMPLATE,
        "note_schema": {
            "note_id": "str，唯一标识（建议 n01/n02…）",
            "field": "str，取值见 fields[].label（五个字段之一）",
            "content": "str，用自己的话概括该字段在这篇论文里的具体内容，避免整段照抄",
            "evidence": "str，支撑 content 的原文关键句/数值/条件",
            "anchor": "object，见 anchor_schema",
            "confidence": "high|medium|low",
            "caveats": "list[str]，未报告/不确定/需人工确认项",
        },
        "anchor_schema": {
            "section": "str|int，章节编号（如 '2.1'）或索引（如 3 或 '§3'），也可用章节标题",
            "para": "int，节内段落序，从 1 起",
            "quote": "str，与 evidence 对应的原文短句，用于回链",
            "kind": "paragraph|figure|table|formula（段落摘录用 paragraph）",
        },
    }


def resolve_section(sections, ref):
    """把锚点里的 section 引用解析为 sections[i]。找不到返回 None。"""
    if ref is None:
        return None
    if isinstance(ref, int):
        s = str(ref).strip()
    else:
        s = str(ref).strip()
    if not s:
        return None
    for sec in sections:
        if s == str(sec["index"]) or s == ("§" + str(sec["index"])):
            return sec
    sl = s.lower()
    for sec in sections:
        if s == sec["number"] or s == sec["key"] or s == sec["title"]:
            return sec
        if sl == str(sec["number"]).lower() or sl == sec["key"].lower() or sl == sec["title"].lower():
            return sec
    sn = _norm_nospace(s).lower()
    for sec in sections:
        if (_norm_nospace(str(sec["number"])).lower() == sn
                or _norm_nospace(sec["key"]).lower() == sn
                or _norm_nospace(sec["title"]).lower() == sn):
            return sec
    return None


def _load_json(path, what):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError as exc:
        print("[%s] 无法读取 %s: %s" % (what, path, exc), file=sys.stderr)
        raise SystemExit(2)
    except ValueError as exc:
        print("[%s] 不是合法 UTF-8 JSON: %s" % (what, exc), file=sys.stderr)
        raise SystemExit(2)
    return data


def _load_notes(path):
    data = _load_json(path, "notes")
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("notes"), list):
        return data["notes"]
    print("[notes] 顶层必须是 list 或含 notes list 的对象: %s" % path, file=sys.stderr)
    raise SystemExit(2)


def validate_notes(notes, sections):
    problems = []
    seen_ids = set()
    coverage = {label: 0 for label in _FIELD_LABELS}

    for i, note in enumerate(notes):
        tag = "[#%d]" % (i + 1)
        if not isinstance(note, dict):
            problems.append("%s 条目必须是对象" % tag)
            continue
        nid = note.get("note_id")
        if not isinstance(nid, str) or not nid.strip():
            problems.append("%s note_id 缺失或不是非空字符串" % tag)
        else:
            if nid in seen_ids:
                problems.append("%s note_id 重复: %s" % (tag, nid))
            seen_ids.add(nid)
        field = note.get("field")
        if field in _FIELD_LABELS:
            coverage[field] += 1
        elif field in _FIELD_KEYS:
            coverage[_FIELD_KEYS[field]] += 1
            problems.append("%s field 建议用中文标签『%s』（当前为 key『%s』）" % (tag, _FIELD_KEYS[field], field))
        else:
            problems.append("%s field 必须是 %s 之一，当前: %r" % (tag, _FIELD_LABELS, field))
        content = note.get("content")
        if not isinstance(content, str) or not content.strip():
            problems.append("%s content 缺失或为空" % tag)
        conf = note.get("confidence")
        if conf is not None and conf not in _CONFIDENCE:
            problems.append("%s confidence 必须是 %s 之一" % (tag, sorted(_CONFIDENCE)))
        anchor = note.get("anchor")
        if not isinstance(anchor, dict):
            problems.append("%s anchor 缺失或不是对象" % tag)
            continue
        sec_ref = anchor.get("section")
        para = anchor.get("para")
        sec = resolve_section(sections, sec_ref)
        if sec is None:
            problems.append("%s anchor.section 无法定位到任何章节: %r" % (tag, sec_ref))
            continue
        if not isinstance(para, int) or para < 1:
            problems.append("%s anchor.para 必须是 >=1 的整数，当前: %r" % (tag, para))
            continue
        if para > sec["para_count"]:
            problems.append("%s anchor.para=%d 超出章节『%s』的段落数 %d" % (
                tag, para, sec.get("title") or sec.get("key"), sec["para_count"]))

    return problems, coverage


def backlink_notes(text, sections, notes):
    lines = text.splitlines()
    results = []
    ok = True
    for i, note in enumerate(notes):
        tag = "[#%d]" % (i + 1)
        nid = note.get("note_id", tag)
        anchor = note.get("anchor") if isinstance(note, dict) else None
        if not isinstance(anchor, dict):
            results.append({"note_id": nid, "resolvable": False,
                            "detail": "anchor 缺失或不是对象"})
            ok = False
            continue
        sec = resolve_section(sections, anchor.get("section"))
        para_ref = anchor.get("para")
        if sec is None or not isinstance(para_ref, int) or para_ref < 1 or para_ref > sec["para_count"]:
            results.append({"note_id": nid, "resolvable": False,
                            "detail": "锚点未通过章节/段落校验，先执行 validate 修复"})
            ok = False
            continue
        par = sec["paragraphs"][para_ref - 1]
        para_text = "\n".join(
            lines[ln - 1] for ln in par["lines"] if 1 <= ln <= len(lines))
        quote = anchor.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            results.append({"note_id": nid, "resolvable": False,
                            "detail": "anchor.quote 缺失（图表/公式类可标注为需人工核对）"})
            ok = False
            continue
        q_ws, p_ws = _norm_ws(quote), _norm_ws(para_text)
        q_ns, p_ns = _norm_nospace(quote), _norm_nospace(para_text)
        in_para = (q_ws and q_ws in p_ws) or (q_ns and q_ns in p_ns)
        if in_para:
            kind = "whitespace-exact" if (q_ws and q_ws in p_ws) else "whitespace-insensitive"
            results.append({
                "note_id": nid, "resolvable": True,
                "location": "%s §%d 第%d段 行%d-%d" % (
                    sec.get("title") or sec.get("key") or str(sec["index"]),
                    sec["index"], para_ref, par["start_line"], par["end_line"]),
                "match": kind,
            })
            continue
        # 回链失败：找全文，说明证据实际落在哪里。
        whole = _norm_nospace(text)
        if _norm_nospace(quote) and _norm_nospace(quote) in whole:
            actual = None
            for s2 in sections:
                for p2 in s2["paragraphs"]:
                    seg = _norm_nospace("\n".join(lines[ln - 1] for ln in p2["lines"] if 1 <= ln <= len(lines)))
                    if _norm_nospace(quote) and _norm_nospace(quote) in seg:
                        actual = "%s §%d 第%d段" % (
                            s2.get("title") or s2.get("key") or str(s2["index"]), s2["index"], p2["para"])
                        break
                if actual:
                    break
            results.append({
                "note_id": nid, "resolvable": False,
                "detail": "锚点与证据不一致：证据片段未位于所锚段落%s，实际可定位到 %s（需修正 anchor）" % (
                    par["para"], actual or "全文某处"),
            })
        else:
            results.append({
                "note_id": nid, "resolvable": False,
                "detail": "无法在原文中找到证据片段：可能涉及图/表/公式、OCR 误差或转写不一致，标记需人工核对",
            })
        ok = False

    return ok, results


# ---------------------------------------------------------------------------
# 自测（沙箱约束：不使用 tempfile 默认临时目录；用脚本同目录 .self_test_<pid>）
# ---------------------------------------------------------------------------

_SAMPLE = """深度学习在材料性能预测中的应用研究

摘要
针对材料性能预测数据稀缺的问题，本文提出一种融合迁移学习的图神经网络方法。
关键词
深度学习；材料性能；迁移学习

一、引言
材料性能预测对新材料研发至关重要。现有方法在中小样本上的泛化能力仍然不足，本文研究问题是如何利用迁移学习提升小样本下的预测精度。

二、材料与方法
本研究数据来自公开材料数据库共 1200 条样本。方法条件为三层图神经网络，学习率 0.001，批次大小 32，并使用五折交叉验证。

2.1 数据集
训练集 900 条，验证集 150 条，测试集 150 条。输入特征为元素组成与晶格参数。

三、结果
结果表明，迁移学习组的预测误差相比基线下降 18%，在测试集上决定系数 R-squared 为 0.91。

四、讨论
本研究的局限在于样本来源单一，且未报告外推至未见材料体系的表现。

五、结论
本文在小样本材料性能预测任务上验证了迁移学习图神经网络的有效性。

参考文献
[1] Author A. Example paper. 2024.
"""

GOOD_NOTES = [
    {
        "note_id": "n01",
        "field": "研究问题",
        "content": "如何利用迁移学习提升小样本材料性能预测精度。",
        "evidence": "研究问题是如何利用迁移学习提升小样本下的预测精度",
        "anchor": {"section": "一", "para": 1, "quote": "现有方法在中小样本上的泛化能力仍然不足", "kind": "paragraph"},
        "confidence": "high",
        "caveats": [],
    },
    {
        "note_id": "n02",
        "field": "数据",
        "content": "公开数据库 1200 条样本，训练/验证/测试分别为 900/150/150。",
        "evidence": "训练集 900 条，验证集 150 条，测试集 150 条",
        "anchor": {"section": "2.1", "para": 1, "quote": "训练集 900 条，验证集 150 条，测试集 150 条", "kind": "paragraph"},
        "confidence": "high",
        "caveats": [],
    },
    {
        "note_id": "n03",
        "field": "方法条件",
        "content": "三层图神经网络，学习率 0.001，批次 32，五折交叉验证。",
        "evidence": "三层图神经网络，学习率 0.001，批次大小 32",
        "anchor": {"section": "二", "para": 1, "quote": "方法条件为三层图神经网络", "kind": "paragraph"},
        "confidence": "high",
        "caveats": [],
    },
    {
        "note_id": "n04",
        "field": "主要发现",
        "content": "迁移学习组误差较基线下降 18%，测试集 R-squared 0.91。",
        "evidence": "预测误差相比基线下降 18%",
        "anchor": {"section": "三", "para": 1, "quote": "迁移学习组的预测误差相比基线下降 18%", "kind": "paragraph"},
        "confidence": "high",
        "caveats": [],
    },
    {
        "note_id": "n05",
        "field": "局限",
        "content": "样本来源单一；未报告外推至未见材料体系的表现。",
        "evidence": "样本来源单一，且未报告外推至未见材料体系的表现",
        "anchor": {"section": "四", "para": 1, "quote": "样本来源单一", "kind": "paragraph"},
        "confidence": "high",
        "caveats": ["外推表现属未报告项"],
    },
]


def _self_test():
    import shutil

    base = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        ".self_test_%d" % os.getpid())
    os.makedirs(base, exist_ok=True)
    code = 1
    try:
        text_path = os.path.join(base, "sample.txt")
        sections_path = os.path.join(base, "sections.json")
        notes_path = os.path.join(base, "notes.json")
        bad_notes_path = os.path.join(base, "bad_notes.json")

        with open(text_path, "w", encoding="utf-8") as fh:
            fh.write(_SAMPLE)

        struct = sectionize_text(_SAMPLE)
        assert struct["meta"]["language_hint"] == "zh", struct["meta"]
        assert len(struct["sections"]) >= 6, len(struct["sections"])
        keys = [s["key"] for s in struct["sections"]]
        assert "2.1" in keys, keys
        assert all("paragraphs" in s and s["para_count"] >= 1 for s in struct["sections"])

        tp = template_payload()
        assert [f["label"] for f in tp["fields"]] == _FIELD_LABELS

        with open(sections_path, "w", encoding="utf-8") as fh:
            json.dump(struct, fh, ensure_ascii=False)
        with open(notes_path, "w", encoding="utf-8") as fh:
            json.dump({"notes": GOOD_NOTES}, fh, ensure_ascii=False)

        problems, coverage = validate_notes(GOOD_NOTES, struct["sections"])
        assert not problems, problems
        assert all(coverage[label] >= 1 for label in _FIELD_LABELS), coverage

        ok, results = backlink_notes(_SAMPLE, struct["sections"], GOOD_NOTES)
        assert ok and all(r["resolvable"] for r in results), results

        # 反向坏例：字段非法 + 锚点越界，应各自报出问题。
        bad = [dict(GOOD_NOTES[0])]
        bad[0]["note_id"] = "bad01"
        bad[0]["field"] = "不存在的字段"
        bad[0]["anchor"] = {"section": "999", "para": 1, "quote": "无所谓", "kind": "paragraph"}
        problems_bad, _ = validate_notes(bad, struct["sections"])
        assert len(problems_bad) >= 2, problems_bad

        # 回链坏例：quote 明显不在原文。
        bad_quote = [dict(GOOD_NOTES[0])]
        bad_quote[0]["anchor"] = {"section": "一", "para": 1,
                                  "quote": "这段文字在材料里根本不存在", "kind": "paragraph"}
        ok2, results2 = backlink_notes(_SAMPLE, struct["sections"], bad_quote)
        assert (not ok2) and (not results2[0]["resolvable"]), results2

        # 异常检测：双栏错序警告。
        disorder = "\n".join(["短行没有句末标点"] * 8)
        ds = sectionize_text("摘要\n" + disorder)
        assert any("双栏" in w for w in ds["warnings"]), ds["warnings"]

        with open(bad_notes_path, "w", encoding="utf-8") as fh:
            json.dump({"notes": bad_quote}, fh, ensure_ascii=False)

        code = 0
    finally:
        shutil.rmtree(base, ignore_errors=True)

    if code != 0:
        print("self-test FAILED")
        return 1
    print("self-test OK")
    return 0


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(
        prog="notes.py",
        description="零依赖文献结构化笔记脚手架（章节切分/字段模板/锚点校验/回链检查）",
    )
    p.add_argument("--self-test", action="store_true", help="运行内建自测")
    sub = p.add_subparsers(dest="cmd", title="子命令（CLI 命令）", metavar="{sectionize,template,validate,backlink}")

    sp = sub.add_parser("sectionize", help="按章节标题切分材料，输出 sections.json")
    sp.add_argument("--text-file", dest="text_file", required=True, metavar="TEXT_FILE",
                    help="原文材料文本路径（.txt/.md/已抽取文本）")
    sp.add_argument("--out", dest="out", default="", metavar="OUT",
                    help="可选：将 sections.json 写入该路径（缺省打印到 stdout）")

    sub.add_parser("template", help="输出统一字段模板（研究问题/数据/方法条件/主要发现/局限）与 schema")

    vp = sub.add_parser("validate", help="校验 notes.json 字段与章节/段落锚点")
    vp.add_argument("--notes-file", dest="notes_file", required=True, metavar="NOTES_FILE",
                    help="笔记 JSON（list 或含 notes list 的对象）")
    vp.add_argument("--sections-file", dest="sections_file", required=True, metavar="SECTIONS_FILE",
                    help="由 sectionize 生成的 sections.json")

    bp = sub.add_parser("backlink", help="回链检查：锚点证据能否在原文定位到对应章节/段落")
    bp.add_argument("--text-file", dest="text_file", required=True, metavar="TEXT_FILE",
                    help="原文材料文本路径")
    bp.add_argument("--sections-file", dest="sections_file", required=True, metavar="SECTIONS_FILE",
                    help="由 sectionize 生成的 sections.json")
    bp.add_argument("--notes-file", dest="notes_file", required=True, metavar="NOTES_FILE",
                    help="笔记 JSON（list 或含 notes list 的对象）")

    args = p.parse_args(argv)

    if args.self_test:
        return _self_test()

    if args.cmd == "template":
        print(json.dumps(template_payload(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "sectionize":
        try:
            with open(args.text_file, "r", encoding="utf-8-sig") as fh:
                text = fh.read()
        except OSError as exc:
            print("[sectionize] 无法读取 %s: %s" % (args.text_file, exc), file=sys.stderr)
            return 2
        struct = sectionize_text(text)
        payload = json.dumps(struct, ensure_ascii=False, indent=2)
        if args.out:
            try:
                with open(args.out, "w", encoding="utf-8") as fh:
                    fh.write(payload)
            except OSError as exc:
                print("[sectionize] 无法写入 %s: %s" % (args.out, exc), file=sys.stderr)
                return 2
        else:
            print(payload)
        return 0

    if args.cmd == "validate":
        notes = _load_notes(args.notes_file)
        sections = _load_json(args.sections_file, "sections")
        if not isinstance(sections, dict) or not isinstance(sections.get("sections"), list):
            print("[validate] sections.json 缺少 sections list", file=sys.stderr)
            return 2
        problems, coverage = validate_notes(notes, sections["sections"])
        report = {
            "ok": not problems,
            "notes": len(notes),
            "sections": len(sections["sections"]),
            "coverage": coverage,
            "problems": problems,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if not problems else 1

    if args.cmd == "backlink":
        notes = _load_notes(args.notes_file)
        sections = _load_json(args.sections_file, "sections")
        if not isinstance(sections, dict) or not isinstance(sections.get("sections"), list):
            print("[backlink] sections.json 缺少 sections list", file=sys.stderr)
            return 2
        try:
            with open(args.text_file, "r", encoding="utf-8-sig") as fh:
                text = fh.read()
        except OSError as exc:
            print("[backlink] 无法读取 %s: %s" % (args.text_file, exc), file=sys.stderr)
            return 2
        ok, results = backlink_notes(text, sections["sections"], notes)
        report = {
            "ok": ok,
            "total": len(notes),
            "resolvable": sum(1 for r in results if r["resolvable"]),
            "results": results,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    p.error("需要子命令（sectionize/template/validate/backlink）或 --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main())