#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopublication 确定性脚手架（零外部依赖）。

把科研结论加工为「可独立判断真假」的原子断言，并为每条断言绑定
最小证据片段、原文位置、主体/关系方向与来源元数据，最后做序列化结构校验。
模型负责理解与判断，本脚本负责确定性的拆分候选、记录构建与结构校验。
约束：不依赖第三方包；不 import tempfile；不 import subprocess。

用法：
  python3 scripts/nanopub.py split --text-file <材料文本文件> [--lang zh|en] [--min-chars N]
  python3 scripts/nanopub.py record --id a1 --text "<断言>" --subject "<主体>" --predicate "<谓词/关系>" --object "<对象>" --direction s_to_o --evidence-quote "<证据片段>" --evidence-location "<原文位置>" --source-id src1
  python3 scripts/nanopub.py source --id src1 --title "<标题>" --authors "A; B" --year 2020 --doi "10.xxxx/yyyy"
  python3 scripts/nanopub.py validate --input <result.json 或 nanopublications.json>
  python3 scripts/nanopub.py fields
  python3 scripts/nanopub.py --self-test
"""

import argparse
import json
import os
import re
import sys

# ---------------------------------------------------------------------------
# 受控词表（方向 / 极性 / 模态 / 证据类型 / 置信度）
# ---------------------------------------------------------------------------
_DIRECTIONS = {"s_to_o", "o_to_s", "undirected", "existence"}
_POLARITIES = {"positive", "negative", "unknown"}
_MODALITIES = {"factual", "conditional", "possible", "inferred"}
_BASIS = {"direct_quote", "indirect", "aggregated", "none"}
_CONFIDENCES = {"high", "medium", "low", "unknown"}
_EVIDENCE_KINDS = {"direct_quote", "indirect"}

_ZH_CONNECTORS = [
    "和", "以及", "并且", "而且", "且", "同时", "此外", "另外", "而",
    "但", "但是", "然而", "不过", "因此", "因而", "所以", "因为", "由于",
    "随后", "然后", "从而", "进而", "并", "或", "或者", "一方面", "另一方面",
    "表明", "提示", "显示", "发现", "证实", "证明", "说明", "导致", "引起",
]
_EN_CONNECTORS = [
    "and", "as well as", "in addition", "moreover", "furthermore", "also",
    "whereas", "but", "however", "therefore", "thus", "because", "since",
    "as a result", "consequently", "then", "subsequently", "or", "either",
    "in contrast", "while", "although", "though", "indicating", "showing",
    "suggesting", "found", "demonstrated", "leading to", "where",
]
_CLAUSE_DELIM = re.compile(r"[，,;；:：]")

_FIELD_DICT = {
    "nanopublication": {
        "id": "断言唯一标识（本次结果内不重复，如 a1）",
        "text": "单条可独立判断真假的断言全文（保持条件与限定范围）",
        "subject": "断言主体（实体、样本、方法、变量等）",
        "predicate": "关系/谓词（动词短语或字段关系，如 'IC50=12.3uM@48h'、'inhibits'）",
        "object": "断言对象（数值、结论、另一实体；存在型断言可为空串）",
        "direction": "关系方向，受控词表：s_to_o / o_to_s / undirected / existence",
        "polarity": "极性：positive / negative / unknown",
        "modality": "模态：factual / conditional / possible / inferred",
        "condition": "生效条件（如温度、剂量、模型种属；无则为空串）",
        "scope": "适用范围或限定（如 n=12、单次实验；无则为空串）",
        "confidence": "置信度：high / medium / low / unknown",
        "basis": "证据类型：direct_quote / indirect / aggregated / none",
        "evidence": "证据列表（每条含 quote/location/kind/page）",
        "source_id": "指向 sources 列表中的来源记录 id",
    },
    "evidence": {
        "quote": "最小充分证据片段（逐字摘自原文）",
        "location": "原文定位：页码/章节/段落/图/表/公式（可人工回溯）",
        "kind": "直接或间接：direct_quote / indirect",
        "page": "页码（未知时空串）",
    },
    "source": {
        "id": "来源唯一标识（如 src1）",
        "title": "论文/材料标题",
        "authors": "作者列表（字符串数组）",
        "year": "出版年份（未知为 null）",
        "venue": "期刊/会议/机构",
        "version": "版本（如 v1、出版版本、预印本）",
        "identifier": "对象：doi / url 至少其一，支持回溯与去重",
        "note": "备注（未知字段、访问状态等）",
    },
}


# ---------------------------------------------------------------------------
# 文本读取与拆分
# ---------------------------------------------------------------------------
def _read_text(path):
    last = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except UnicodeDecodeError as exc:
            last = exc
    raise ValueError("无法以常见编码读取 %s: %s" % (path, last))


_ZH_END = set("。！？!?；;")


def _sentence_spans(text):
    """返回句子位置 [(start, end), ...]，end 不含句末空白。"""
    n = len(text)
    spans = []
    start = 0
    i = 0
    while i < n:
        ch = text[i]
        if ch in _ZH_END:
            spans.append((start, i + 1))
            start = i + 1
            i += 1
            continue
        if ch == "\n":
            spans.append((start, i + 1))
            start = i + 1
            i += 1
            continue
        if ch in ".!?":
            nxt_ok = False
            if i + 1 >= n:
                nxt_ok = True
            elif text[i + 1] in " \t":
                k = i + 1
                while k < n and text[k] in " \t":
                    k += 1
                if k >= n:
                    nxt_ok = True
                else:
                    c = text[k]
                    nxt_ok = c == "\n" or c.isupper() or c.isdigit()
            if nxt_ok:
                spans.append((start, i + 1))
                start = i + 1
        i += 1
    if start < n:
        spans.append((start, n))
    return [(s, e) for (s, e) in spans if text[s:e].strip()]


def _segments_of(sentence, lang):
    """把一个句子按连接词与并列/分句标点切成候选片段（截断连接词本身）。"""
    conns = []
    if lang in (None, "zh"):
        conns.extend(_ZH_CONNECTORS)
    if lang in (None, "en"):
        conns.extend(_EN_CONNECTORS)

    cut_positions = set()
    for m in _CLAUSE_DELIM.finditer(sentence):
        cut_positions.add(m.start())

    for conn in sorted(set(conns), key=len, reverse=True):
        if conn.strip() == "":
            continue
        has_ascii = any(ord(c) < 128 for c in conn)
        if has_ascii:
            pattern = r"\b" + re.escape(conn) + r"\b"
        else:
            pattern = re.escape(conn)
        for m in re.finditer(pattern, sentence):
            cut_positions.add(m.start())

    cuts = sorted(cut_positions)
    if not cuts:
        return [sentence]

    segments = []
    prev = 0
    for pos in cuts:
        seg = sentence[prev:pos].strip()
        if seg:
            segments.append(seg)
        prev = pos
    tail = sentence[prev:].strip()
    if tail:
        segments.append(tail)
    return segments or [sentence]


def _assertion_like(seg, min_chars):
    core = re.sub(r"\s+", "", seg)
    if len(core) < min_chars:
        return False
    cjk = sum(1 for c in core if "\u4e00" <= c <= "\u9fff")
    ascii_letters = sum(1 for c in core if ("a" <= c <= "z") or ("A" <= c <= "Z"))
    return cjk >= 2 or ascii_letters >= 3


def split_candidates(text, lang=None, min_chars=6):
    """复合句 -> 原子断言候选（带原文 span 与句/子句编号）。"""
    out = []
    base_sentences = []
    for (rs, re_end) in _sentence_spans(text):
        raw = text[rs:re_end]
        core = raw.strip()
        if not core:
            continue
        lead = raw.find(core)
        base_sentences.append((core, rs + lead))
    for s_index, (sentence, sent_start) in enumerate(base_sentences, 1):
        segments = _segments_of(sentence, lang)
        for k, seg in enumerate(segments, 1):
            if not seg or not _assertion_like(seg, min_chars):
                continue
            found_at = text.find(seg, sent_start)
            if found_at < 0:
                found_at = sent_start
            out.append({
                "id": "c%d" % (len(out) + 1),
                "text": seg,
                "span": [found_at, found_at + len(seg)],
                "sentence": s_index,
                "clause": k,
                "kind": "sentence" if len(segments) == 1 else "clause",
            })
    return out


# ---------------------------------------------------------------------------
# 记录构建
# ---------------------------------------------------------------------------
def _require(name, value):
    if value is None or not str(value).strip():
        raise ValueError("%s 不能为空" % name)
    return str(value).strip()


def _ensure_vocab(name, value, vocab):
    if value not in vocab:
        raise ValueError("%s 必须是 {%s} 之一，得到 %r" % (name, ", ".join(sorted(vocab)), value))
    return value


def build_record(args):
    rid = _require("id", args.id)
    text = _require("text", args.text)
    subject = _require("subject", args.subject)
    predicate = _require("predicate", args.predicate)
    object_ = args.object if args.object is not None else ""
    direction = _ensure_vocab("direction", args.direction, _DIRECTIONS)
    polarity = _ensure_vocab("polarity", args.polarity, _POLARITIES)
    modality = _ensure_vocab("modality", args.modality, _MODALITIES)
    confidence = _ensure_vocab("confidence", args.confidence, _CONFIDENCES)
    basis = _ensure_vocab("basis", args.basis, _BASIS)

    quotes = args.evidence_quote or []
    locations = args.evidence_location or []
    kinds = args.evidence_kind or []
    pages = args.evidence_page or []

    if not quotes or not locations:
        raise ValueError("至少一条 --evidence-quote 与 --evidence-location")
    if len(quotes) != len(locations):
        raise ValueError("--evidence-quote 与 --evidence-location 数量不一致")
    if kinds and len(kinds) != len(quotes):
        raise ValueError("--evidence-kind 数量与证据条数不一致")
    if pages and len(pages) != len(quotes):
        raise ValueError("--evidence-page 数量与证据条数不一致")

    evidence = []
    for i, q in enumerate(quotes):
        q = _require("evidence-quote", q)
        loc = _require("evidence-location", locations[i])
        kind = kinds[i] if kinds else "direct_quote"
        kind = _ensure_vocab("evidence-kind", kind, _EVIDENCE_KINDS)
        page = (pages[i] or "").strip() if pages else ""
        evidence.append({
            "quote": q,
            "location": loc,
            "kind": kind,
            "page": page,
        })

    rec = {
        "id": rid,
        "text": text,
        "subject": subject,
        "predicate": predicate,
        "object": object_.strip() if object_ else "",
        "direction": direction,
        "polarity": polarity,
        "modality": modality,
        "condition": (args.condition or "").strip(),
        "scope": (args.scope or "").strip(),
        "confidence": confidence,
        "basis": basis,
        "evidence": evidence,
        "source_id": _require("source-id", args.source_id),
    }
    return rec


def build_source(args):
    sid = _require("id", args.id)
    title = _require("title", args.title)
    authors = []
    if args.authors:
        authors = [a.strip() for a in re.split(r"[;；]", args.authors) if a.strip()]
    year = None
    if args.year:
        raw = str(args.year).strip()
        if not re.fullmatch(r"\d{3,4}", raw):
            raise ValueError("year 需为 3-4 位数字，得到 %r" % args.year)
        year = int(raw)
    rec = {
        "id": sid,
        "title": title,
        "authors": authors,
        "year": year,
        "venue": (args.venue or "").strip(),
        "version": (args.version or "").strip(),
        "identifier": {
            "doi": (args.doi or "").strip(),
            "url": (args.url or "").strip(),
        },
        "note": (args.note or "").strip(),
    }
    return rec


# ---------------------------------------------------------------------------
# 结构校验
# ---------------------------------------------------------------------------
def _iter_records(data):
    if isinstance(data, dict):
        records = data.get("nanopublications")
        sources = data.get("sources", [])
        return records, sources
    if isinstance(data, list):
        return data, []
    return None, []


def check_nanopub(data):
    """返回问题列表；空列表表示通过。"""
    problems = []
    records, sources = _iter_records(data)
    if records is None:
        problems.append("输入必须是 JSON 对象（含 nanopublications）或 JSON 数组")
        return problems
    if not isinstance(records, list):
        problems.append("nanopublications 必须是列表")
        return problems
    if not records:
        problems.append("nanopublications 不能为空")
        return problems

    source_ids = set()
    if sources:
        if not isinstance(sources, list):
            problems.append("sources 必须是列表")
        else:
            for s in sources:
                if not isinstance(s, dict) or not s.get("id"):
                    problems.append("sources 中每条必须是有非空 id 的对象")
                else:
                    source_ids.add(s["id"])

    seen = set()
    for idx, rec in enumerate(records):
        pos = "nanopublications[%d]" % idx
        if not isinstance(rec, dict):
            problems.append("%s 必须是对象" % pos)
            continue
        rid = rec.get("id")
        if not isinstance(rid, str) or not rid.strip():
            problems.append("%s.id 缺失或不是非空字符串" % pos)
        elif rid in seen:
            problems.append("%s.id=%r 重复" % (pos, rid))
        else:
            seen.add(rid)

        for field in ("text", "subject", "predicate"):
            v = rec.get(field)
            if not isinstance(v, str) or not v.strip():
                problems.append("%s.%s 缺失或不是非空字符串" % (pos, field))

        direction = rec.get("direction")
        if direction not in _DIRECTIONS:
            problems.append("%s.direction 必须是 {%s} 之一，得到 %r"
                            % (pos, ", ".join(sorted(_DIRECTIONS)), direction))

        for field, vocab in (("polarity", _POLARITIES), ("modality", _MODALITIES),
                             ("confidence", _CONFIDENCES), ("basis", _BASIS)):
            if field in rec and rec.get(field) not in vocab:
                problems.append("%s.%s 必须是 {%s} 之一，得到 %r"
                                % (pos, field, ", ".join(sorted(vocab)), rec.get(field)))

        evidence = rec.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            problems.append("%s.evidence 必须是非空列表" % pos)
        else:
            for j, ev in enumerate(evidence):
                epos = "%s.evidence[%d]" % (pos, j)
                if not isinstance(ev, dict):
                    problems.append("%s 必须是对象" % epos)
                    continue
                quote = ev.get("quote")
                if not isinstance(quote, str) or not quote.strip():
                    problems.append("%s.quote 缺失或为空" % epos)
                location = ev.get("location")
                if not isinstance(location, str) or not location.strip():
                    problems.append("%s.location 缺失或为空" % epos)
                if "kind" in ev and ev.get("kind") not in _EVIDENCE_KINDS:
                    problems.append("%s.kind 必须是 {%s} 之一"
                                    % (epos, ", ".join(sorted(_EVIDENCE_KINDS))))

        src = rec.get("source_id")
        if not isinstance(src, str) or not src.strip():
            problems.append("%s.source_id 缺失或不是非空字符串" % pos)
        elif sources and isinstance(src, str) and src not in source_ids:
            problems.append("%s.source_id=%r 未在 sources 中找到" % (pos, src))

    return problems


def validate_path(path):
    if not os.path.exists(path):
        print("FAIL: 文件不存在: %s" % path)
        return 1
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError as exc:
        print("FAIL: 无法读取 %s: %s" % (path, exc))
        return 1
    except ValueError as exc:
        print("FAIL: 不是合法 UTF-8 JSON %s: %s" % (path, exc))
        return 1
    problems = check_nanopub(data)
    if problems:
        for p in problems:
            print("FAIL: %s" % p)
        return 1
    print("PASS: nanopublication 结构校验通过")
    return 0


# ---------------------------------------------------------------------------
# 内建自测
# ---------------------------------------------------------------------------
def _self_test():
    import shutil

    base = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        ".self_test_%d" % os.getpid())
    os.makedirs(base, exist_ok=True)
    try:
        # 1) 复合句拆分：应产出多条候选且 span 精确对回原文
        compound = ("化合物A抑制该激酶，并且IC50为12.3uM，"
                    "同时其活性比化合物B高约3倍。该结果见Figure 2。")
        cands = split_candidates(compound, lang="zh", min_chars=3)
        assert len(cands) >= 3, "拆分候选不足: %r" % cands
        for c in cands:
            assert set(c) == {"id", "text", "span", "sentence", "clause", "kind"}, c
            s, e = c["span"]
            assert compound[s:e] == c["text"], "span 对回失败: %r" % c

        # 2) 记录构建：主体/谓词/方向/证据/来源齐全
        args = argparse.Namespace(
            id="a1", text="化合物A在48h的IC50为12.3uM",
            subject="化合物A", predicate="IC50=12.3uM@48h",
            object="12.3uM", direction="s_to_o",
            polarity="positive", modality="factual",
            condition="", scope="n=3",
            confidence="high", basis="direct_quote",
            evidence_quote=["IC50 = 12.3 uM (48 h)"],
            evidence_location=["Results 3.2 第2段 Figure 2"],
            evidence_kind=["direct_quote"],
            evidence_page=["4"],
            source_id="src1",
        )
        rec = build_record(args)
        assert rec["direction"] == "s_to_o"
        assert rec["evidence"][0]["quote"].startswith("IC50")
        assert rec["evidence"][0]["location"].find("Figure 2") >= 0
        assert rec["source_id"] == "src1"

        # 3) 来源元数据构建
        sargs = argparse.Namespace(
            id="src1", title="Example Paper", authors="Alice; Bob",
            year="2020", venue="J. Example", version="v1",
            doi="10.1000/example", url="", note="",
        )
        src = build_source(sargs)
        assert src["authors"] == ["Alice", "Bob"] and src["year"] == 2020
        assert src["identifier"]["doi"] == "10.1000/example"

        # 4) 结构校验：好数据通过，坏数据（缺证据/方向非法）被识别
        good = {"nanopublications": [rec], "sources": [src]}
        assert check_nanopub(good) == [], check_nanopub(good)

        broken = {"nanopublications": [dict(rec, direction="bad",
                                            evidence=[])], "sources": [src]}
        probs = check_nanopub(broken)
        assert probs, "坏数据未被识别"
        assert any("direction" in p for p in probs)
        assert any("evidence" in p for p in probs)

        # 5) 字段字典可用
        assert set(_FIELD_DICT) == {"nanopublication", "evidence", "source"}
    finally:
        shutil.rmtree(base, ignore_errors=True)

    print("self-test OK")
    return 0


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def main(argv=None):
    epilog = (
        "示例：\n"
        "python3 scripts/nanopub.py split --text-file /app/work/material.txt --lang zh\n"
        "python3 scripts/nanopub.py record --id a1 --text \"化合物A在48h的IC50为12.3uM\" --subject \"化合物A\" --predicate \"IC50=12.3uM@48h\" --object \"12.3uM\" --direction s_to_o --evidence-quote \"IC50 = 12.3 uM (48 h)\" --evidence-location \"Results 3.2 第2段 Figure 2\" --source-id src1\n"
        "python3 scripts/nanopub.py source --id src1 --title \"Example Paper\" --authors \"Alice; Bob\" --year 2020 --doi \"10.1000/example\"\n"
        "python3 scripts/nanopub.py validate --input /app/output/result.json\n"
        "python3 scripts/nanopub.py fields\n"
        "python3 scripts/nanopub.py --self-test\n"
    )
    parser = argparse.ArgumentParser(
        description="Nanopublication 确定性脚手架（零依赖）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=epilog,
    )
    parser.add_argument("--self-test", action="store_true", help="运行内建自测")
    sub = parser.add_subparsers(dest="cmd")

    sp = sub.add_parser("split", help="把复合句拆成原子断言候选")
    sp.add_argument("--text-file", required=True, help="材料文本文件路径")
    sp.add_argument("--lang", choices=["zh", "en"], default=None,
                    help="连接词语言；缺省为 zh+en 混合")
    sp.add_argument("--min-chars", type=int, default=6,
                    help="候选最小有效长度（去空白后），默认 6")

    rp = sub.add_parser("record", help="构建单条 nanopublication 记录")
    rp.add_argument("--id", required=True)
    rp.add_argument("--text", required=True)
    rp.add_argument("--subject", required=True)
    rp.add_argument("--predicate", required=True)
    rp.add_argument("--object", default=None)
    rp.add_argument("--direction", default="s_to_o",
                    help="s_to_o / o_to_s / undirected / existence，默认 s_to_o")
    rp.add_argument("--polarity", default="unknown",
                    help="positive / negative / unknown，默认 unknown")
    rp.add_argument("--modality", default="factual",
                    help="factual / conditional / possible / inferred，默认 factual")
    rp.add_argument("--condition", default="")
    rp.add_argument("--scope", default="")
    rp.add_argument("--confidence", default="unknown",
                    help="high / medium / low / unknown，默认 unknown")
    rp.add_argument("--basis", default="direct_quote",
                    help="direct_quote / indirect / aggregated / none，默认 direct_quote")
    rp.add_argument("--evidence-quote", action="append", dest="evidence_quote",
                    help="证据片段（可重复）", required=True)
    rp.add_argument("--evidence-location", action="append", dest="evidence_location",
                    help="证据位置（可重复，与 quote 一一对应）", required=True)
    rp.add_argument("--evidence-kind", action="append", dest="evidence_kind",
                    help="证据类型（可重复，默认 direct_quote）")
    rp.add_argument("--evidence-page", action="append", dest="evidence_page",
                    help="页码（可重复，默认空）")
    rp.add_argument("--source-id", required=True)

    sp2 = sub.add_parser("source", help="构建来源元数据记录")
    sp2.add_argument("--id", required=True)
    sp2.add_argument("--title", required=True)
    sp2.add_argument("--authors", default="")
    sp2.add_argument("--year", default=None)
    sp2.add_argument("--venue", default="")
    sp2.add_argument("--version", default="")
    sp2.add_argument("--doi", default="")
    sp2.add_argument("--url", default="")
    sp2.add_argument("--note", default="")

    vp = sub.add_parser("validate", help="校验序列化结构（断言/证据/来源必备字段）")
    vp.add_argument("--input", required=True)

    sub.add_parser("fields", help="输出字段字典与受控词表")

    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    if args.cmd == "fields":
        print(json.dumps({"fields": _FIELD_DICT,
                          "vocabulary": {
                              "direction": sorted(_DIRECTIONS),
                              "polarity": sorted(_POLARITIES),
                              "modality": sorted(_MODALITIES),
                              "basis": sorted(_BASIS),
                              "confidence": sorted(_CONFIDENCES),
                              "evidence_kind": sorted(_EVIDENCE_KINDS),
                          }}, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "split":
        text = _read_text(args.text_file)
        cands = split_candidates(text, lang=args.lang, min_chars=args.min_chars)
        print(json.dumps(cands, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "record":
        try:
            rec = build_record(args)
        except ValueError as exc:
            print("error:", exc, file=sys.stderr)
            return 2
        print(json.dumps(rec, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "source":
        try:
            src = build_source(args)
        except ValueError as exc:
            print("error:", exc, file=sys.stderr)
            return 2
        print(json.dumps(src, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "validate":
        return validate_path(args.input)
    parser.error("需要子命令（split/record/source/validate/fields）或 --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main())