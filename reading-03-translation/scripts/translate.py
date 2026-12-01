#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文献翻译的确定性脚手架（零外部依赖，仅 Python 标准库）。

模型负责真正的翻译与术语定名，脚本负责可复核、可重复的确定性部分：
  1) terms    术语候选抽取（缩写、括号双语、引号术语），供模型锁定为术语表；
  2) split    按段落/句子切分并生成段号与句子号（p1 / p1s1），支撑对齐与定位；
  3) protect  抽取翻译中必须保持不变的片段（公式、文献编号、引用标记、图表编号、数字单位）；
  4) align    双语段落对齐记录，检测漏段/多段/错位；
  5) check    翻译后不变式检查：数字单位/图表编号/文献编号/引用标记/公式/统计量是否与原文一致。

用法：
  python scripts/translate.py terms --text-file <file>
  python scripts/translate.py split --text-file <file>
  python scripts/translate.py protect --text-file <file>
  python scripts/translate.py align --source-file <src> --target-file <tgt>
  python scripts/translate.py check --source-file <src> --target-file <tgt>
  python scripts/translate.py --self-test
"""

import argparse
import json
import os
import re
import shutil
import sys
from collections import Counter

# ---------------- 需要保持不变的片段的识别规则 ----------------
_UNIT = (
    r"%|‰|°C|℃|°F|K|"
    r"mg/mL|g/mol|mol/L|"
    r"mM|μM|uM|nM|pM|M|"
    r"μg|ug|µg|mg|ng|pg|kg|g|"
    r"mL|ml|μl|ul|µl|L|"
    r"min|ms|hr|h|s|"
    r"kHz|MHz|GHz|Hz|"
    r"nm|μm|um|µm|mm|cm|km|m|Å|"
    r"MPa|kPa|GPa|Pa|bar|psi|"
    r"eV|keV|MeV|GeV|dB|Da|kDa|"
    r"U|IU|AU|mol|rpm"
)
_NUM = r"(?<![\w.])[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?"
_EXP = r"(?:[×xX]\s*10\s*\^?\s*-?\d+)?"
_RE_NUMBER_UNIT = re.compile(
    _NUM + r"\s*" + _EXP + r"\s*" + r"(?:" + _UNIT + r")(?![\w])")

_RE_FIGTAB = re.compile(r"(?i)(Figure|Fig\.?|Table|图|表)\s*(\d+[A-Za-z]?)")
_RE_CITE_BRACKET = re.compile(
    r"\[(\d+(?:\s*[-,–−]\s*\d+)?(?:\s*,\s*\d+(?:\s*[-,–−]\s*\d+)?)*)\]")
_RE_CITE_CMD = re.compile(
    r"\\(?:citet|citep|citealp|citeauthor|citeyear|cite)\*?\{([^{}]*)\}")
_RE_STAT = re.compile(
    r"(?<![\w])(p|P|n|N|r|R|t|F|df|κ|λ|χ2|χ²)\s*=\s*"
    r"([+-]?(?:\d+(?:\.\d+)?)(?:[eE][+-]?\d+)?)")

_FORMULAS = [
    re.compile(r"\$\$(.+?)\$\$", re.S),
    re.compile(r"\$([^$\n]+)\$"),
    re.compile(r"\\\[(.+?)\\\]", re.S),
    re.compile(r"\\\((.+?)\\\)", re.S),
    re.compile(r"\\begin\{(?:equation|align|align\*|equation\*|displaymath|cases)\}"
               r"(.+?)\\end\{(?:equation|align|align\*|equation\*|displaymath|cases)\}", re.S),
]

# ---------------- 术语候选识别规则 ----------------
_RE_ACRONYM = re.compile(r"(?<![\w])[A-Z][A-Z0-9]{1,}(?:-[A-Z0-9]+)*(?![\w])")
_RE_QUOTED = re.compile(r'["“]([^"”\n]{2,40})["”]')
_RE_BI_EN_ABBR = re.compile(
    r"([A-Za-z][A-Za-z \-]{2,40})\s*[（(]([A-Z][A-Z0-9]{1,})[）)]")
_RE_BI_ZH_EN = re.compile(
    r"([\u4e00-\u9fff][\u4e00-\u9fff·]{1,20})\s*[（(]([A-Za-z][A-Za-z0-9 \-]{2,40})[）)]")

_SENT_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")

_PROTECTED_KINDS = ("formula", "cite_number", "cite_marker",
                    "figure_number", "table_number", "number_unit", "statistic")


def _read(path):
    """读取 UTF-8 文本，失败时显式报错。"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError as exc:
        raise SystemExit("无法读取 %s: %s" % (path, exc))


def _compact(s):
    """去空白后的紧凑形式，用于逐字保留项的比较。"""
    return re.sub(r"\s+", "", s or "")


def _norm_num(s):
    """数值/单位规范化：统一全角字符、乘号与负号写法，便于跨语言比较。"""
    s = _compact(s)
    s = s.replace("℃", "°C").replace("µ", "μ").replace("Μ", "μ")
    s = s.replace("×", "x").replace("X", "x")
    s = s.replace("−", "-").replace("–", "-").replace("，", ",")
    return s


def _expand_range(token):
    token = token.replace("−", "-").replace("–", "-")
    m = re.match(r"^(\d+)\s*-\s*(\d+)$", token)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if b >= a:
            return list(range(a, b + 1))
    return [int(token.strip())]


def analyze(text):
    """抽取翻译中必须保持不变的片段，返回可序列化的条目列表。

    每条目含 text（原文片段）、kind（类别）、pos（字符起始位置）、
    norm（用于不变式比较的规范化形式）。
    """
    items = []

    for pat in _FORMULAS:
        for m in pat.finditer(text):
            inner = m.group(1).strip()
            if inner:
                items.append({"text": inner, "kind": "formula",
                              "pos": m.start(), "norm": _compact(inner)})

    for m in _RE_CITE_BRACKET.finditer(text):
        nums = []
        for part in m.group(1).split(","):
            if part.strip():
                nums.extend(_expand_range(part.strip()))
        items.append({"text": m.group(0), "kind": "cite_number",
                      "pos": m.start(),
                      "norm": "cite:" + ",".join(str(n) for n in sorted(nums))})

    for m in _RE_CITE_CMD.finditer(text):
        raw = m.group(0)
        items.append({"text": raw, "kind": "cite_marker",
                      "pos": m.start(), "norm": _compact(raw)})

    for m in _RE_FIGTAB.finditer(text):
        key = m.group(1).lower()
        num = m.group(2)
        kind = "figure_number" if key in ("figure", "fig", "fig.", "图") else "table_number"
        items.append({"text": m.group(0), "kind": kind,
                      "pos": m.start(), "norm": kind + ":" + num.lower()})

    for m in _RE_NUMBER_UNIT.finditer(text):
        s = m.group(0).strip()
        items.append({"text": s, "kind": "number_unit",
                      "pos": m.start(), "norm": "num:" + _norm_num(s)})

    for m in _RE_STAT.finditer(text):
        key, val = m.group(1), m.group(2)
        items.append({"text": m.group(0), "kind": "statistic",
                      "pos": m.start(), "norm": "stat:" + key.lower() + "=" + val})

    return items


def split_paragraphs(text):
    """按空行切分段落；无空行时退化为按行切分（兼容 PDF 硬换行文字层）。"""
    if re.search(r"\n\s*\n", text):
        parts = re.split(r"\n\s*\n", text)
    else:
        parts = text.splitlines()
    return [p.strip() for p in parts if p.strip()]


def split_sentences(para):
    chunks = _SENT_SPLIT.split(para)
    return [c.strip() for c in chunks if c.strip()]


def split_segments(text):
    """生成段落/句子两级段号，供对齐与回指定位。"""
    segs = []
    for pi, para in enumerate(split_paragraphs(text), 1):
        sentences = split_sentences(para)
        segs.append({
            "id": "p%d" % pi,
            "text": para,
            "sentences": [{"id": "p%ds%d" % (pi, si), "text": s}
                          for si, s in enumerate(sentences, 1)]
        })
    return segs


def extract_terms(text):
    """抽取候选术语：缩写、专名短语句（完整形式+缩写/中文）、引号术语。

    输出中的 translation 为空、locked=False，表示由模型定名并锁定；
    脚本只保证「同一术语的可重复抽取」，不代替定名决策。
    """
    seen = set()
    terms = []

    def add(src, kind, pos):
        src = (src or "").strip()
        if not src:
            return
        if src in seen:
            return
        seen.add(src)
        terms.append({"source": src, "kind": kind,
                      "translation": None, "locked": False, "pos": pos})

    for m in _RE_ACRONYM.finditer(text):
        add(m.group(0), "acronym", m.start())
    for m in _RE_QUOTED.finditer(text):
        add(m.group(1), "quoted", m.start())
    for m in _RE_BI_EN_ABBR.finditer(text):
        add(m.group(1), "term_with_abbr", m.start())
        add(m.group(2), "abbr", m.start())
    for m in _RE_BI_ZH_EN.finditer(text):
        add(m.group(1), "zh_term_with_en", m.start())
        add(m.group(2), "en_term", m.start())
    return terms


def align(source_text, target_text):
    """双语段落对齐：按段号一一对应，显式报告漏段/多段。"""
    src = split_paragraphs(source_text)
    tgt = split_paragraphs(target_text)
    records = []
    n = max(len(src), len(tgt))
    for i in range(n):
        s = src[i] if i < len(src) else None
        t = tgt[i] if i < len(tgt) else None
        if s is None:
            status = "extra_target"
        elif t is None:
            status = "missing_target"
        else:
            status = "aligned"
        records.append({
            "index": i + 1,
            "source_id": "p%d" % (i + 1),
            "target_id": "p%d" % (i + 1),
            "source": s,
            "target": t,
            "status": status,
        })
    summary = {
        "source_paragraphs": len(src),
        "target_paragraphs": len(tgt),
        "aligned": min(len(src), len(tgt)),
        "missing_target": [r["source_id"] for r in records
                           if r["status"] == "missing_target"],
        "extra_target": [r["target_id"] for r in records
                         if r["status"] == "extra_target"],
    }
    return {"records": records, "summary": summary}


def check_invariants(source_text, target_text):
    """翻译后不变式检查：源片段集合与目标片段集合对比。

    conclusion=ok 表示轮查未发现缺失/改动；review 表示存在需回原文确认的项。
    """
    src = analyze(source_text)
    tgt = analyze(target_text)
    issues = []

    def groups(items, kind):
        return [i for i in items if i["kind"] == kind]

    # 公式与引用命令：逐字保留（比较规范化字符串集合）
    for kind in ("formula", "cite_marker"):
        src_norms = {i["norm"] for i in groups(src, kind)}
        tgt_norms = {i["norm"] for i in groups(tgt, kind)}
        for n in sorted(src_norms):
            if n not in tgt_norms:
                issues.append({"kind": kind, "token": n,
                               "note": "原文必保留项未在译文中找到"})
        extra = tgt_norms - src_norms
        if extra:
            issues.append({"kind": kind, "added": sorted(extra),
                           "note": "译文中出现原文没有的必保留项"})

    # 引用编号、图表编号、数字单位、统计量：多重集比较（顺序无关，允许换语种表述）
    for kind in ("cite_number", "figure_number", "table_number",
                 "number_unit", "statistic"):
        src_list = sorted(i["norm"] for i in groups(src, kind))
        tgt_list = sorted(i["norm"] for i in groups(tgt, kind))
        if src_list != tgt_list:
            sc = Counter(src_list)
            tc = Counter(tgt_list)
            missing = list((sc - tc).elements())
            added = list((tc - sc).elements())
            if missing:
                issues.append({"kind": kind, "missing": missing,
                               "note": "译文缺失或改动原文的 %s" % kind})
            if added:
                issues.append({"kind": kind, "added": added,
                               "note": "译文出现新增的 %s" % kind})

    conclusion = "ok" if not issues else "review"
    return {
        "conclusion": conclusion,
        "source_counts": {k: len(groups(src, k)) for k in _PROTECTED_KINDS},
        "target_counts": {k: len(groups(tgt, k)) for k in _PROTECTED_KINDS},
        "issues": issues,
    }


def _self_test():
    # 不依赖系统临时目录：在脚本同目录建 .self_test_<pid>，完成后清理。
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        ".self_test_%d" % os.getpid())
    os.makedirs(base, exist_ok=True)
    try:
        src = (
            "Machine learning improves drug screening.\n"
            "\n"
            "Nuclear magnetic resonance (NMR) was recorded at 37 °C for n=12 samples,\n"
            "yield 12.5% and concentration 3.8 ×10^3 mg/mL.\n"
            "The model in Eq. $\\hat{y} = W x + b$ fits with r=0.82 (p=0.01).\n"
            "Results are shown in Figure 3 and Table 2, consistent with [3,5] and \\cite{smith2020}.\n"
        )
        good = (
            "机器学习改进药物筛选。\n"
            "\n"
            "核磁共振（NMR）在 37 °C 对 n=12 个样本记录，\n"
            "产率 12.5%，浓度 3.8 ×10^3 mg/mL。\n"
            "式 $\\hat{y} = W x + b$ 中的模型以 r=0.82（p=0.01）拟合。\n"
            "结果见图 3 与表 2，与 [3,5] 及 \\cite{smith2020} 一致。\n"
        )
        bad = good.replace("37 °C", "38 °C")

        src_path = os.path.join(base, "src.txt")
        good_path = os.path.join(base, "good.txt")
        bad_path = os.path.join(base, "bad.txt")
        with open(src_path, "w", encoding="utf-8") as fh:
            fh.write(src)
        with open(good_path, "w", encoding="utf-8") as fh:
            fh.write(good)
        with open(bad_path, "w", encoding="utf-8") as fh:
            fh.write(bad)

        # 术语抽取：能识别缩写与「完整形式(缩写)」双语词
        terms = extract_terms(_read(src_path))
        kinds = {t["kind"] for t in terms}
        assert "acronym" in kinds, kinds
        assert "term_with_abbr" in kinds, kinds
        assert all(t["locked"] is False and "translation" in t for t in terms)

        # 切分：产生段落与句子两级段号
        segs = split_segments(_read(src_path))
        assert len(segs) >= 2, "期望至少 2 段"
        assert segs[0]["id"] == "p1"
        assert any(s["id"] == "p1s1" for s in segs[0]["sentences"])

        # 保护片段：识别全部核心类别
        prot = analyze(_read(src_path))
        prot_kinds = {i["kind"] for i in prot}
        for k in ("formula", "cite_number", "cite_marker",
                  "figure_number", "table_number", "number_unit", "statistic"):
            assert k in prot_kinds, "缺少类别 %s: %s" % (k, prot_kinds)

        # 对齐：不动数字的译文应逐段对齐
        al = align(_read(src_path), _read(good_path))
        assert al["summary"]["aligned"] == al["summary"]["source_paragraphs"]

        # 不变式：good 通过；bad（改动单位）必须被检出
        gc = check_invariants(_read(src_path), _read(good_path))
        assert gc["conclusion"] == "ok", gc["issues"]
        bc = check_invariants(_read(src_path), _read(bad_path))
        assert bc["conclusion"] == "review"
        assert any(i["kind"] == "number_unit" for i in bc["issues"]), bc["issues"]

        print("self-test OK")
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="translate.py",
        description="文献翻译的确定性脚手架（零外部依赖，仅标准库）")
    p.add_argument("--self-test", action="store_true", help="运行内建自测")
    sub = p.add_subparsers(dest="cmd")

    tp = sub.add_parser("terms", help="术语候选抽取（供模型锁定为术语表）")
    tp.add_argument("--text-file", required=True, help="源文本文件（UTF-8）")

    sp = sub.add_parser("split", help="按段落/句子切分并生成段号")
    sp.add_argument("--text-file", required=True, help="源文本文件（UTF-8）")

    pp = sub.add_parser("protect", help="抽取需保持不变的片段")
    pp.add_argument("--text-file", required=True, help="源文本文件（UTF-8）")

    ap = sub.add_parser("align", help="双语段落对齐记录")
    ap.add_argument("--source-file", required=True, help="源文本文件（UTF-8）")
    ap.add_argument("--target-file", required=True, help="目标文本文件（UTF-8）")

    cp = sub.add_parser("check", help="翻译后不变式检查")
    cp.add_argument("--source-file", required=True, help="源文本文件（UTF-8）")
    cp.add_argument("--target-file", required=True, help="目标文本文件（UTF-8）")

    args = p.parse_args(argv)

    if args.self_test:
        _self_test()
        return 0
    if args.cmd == "terms":
        print(json.dumps(extract_terms(_read(args.text_file)),
                         ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "split":
        print(json.dumps(split_segments(_read(args.text_file)),
                         ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "protect":
        out = [{"text": i["text"], "kind": i["kind"], "pos": i["pos"]}
               for i in analyze(_read(args.text_file))]
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "align":
        print(json.dumps(align(_read(args.source_file), _read(args.target_file)),
                         ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "check":
        print(json.dumps(check_invariants(_read(args.source_file),
                                          _read(args.target_file)),
                         ensure_ascii=False, indent=2))
        return 0
    p.error("需要子命令（terms/split/protect/align/check）或 --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main())