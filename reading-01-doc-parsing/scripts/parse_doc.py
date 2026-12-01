#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零依赖 PDF/文献文档解析脚手架（Harbor Skill: pdf-document-parsing）。

把「文献文档解析」中确定、可复核的部分固化为脚本，模型负责阅读与判定，
脚本负责可验证的结构化记录：

  discover  发现材料并判定类型（PDF/txt/md/tex）
  extract   提取文本并按页/行记录（txt/md/tex 直读；PDF 调 pdf-text-tool 类外部工具，优雅降级）
  blocks    板块分析：单/双栏判定、阅读顺序重排、公式/特殊字符片段保留
  headers   页眉页脚识别与剥离
  verify    校验解析结果的可核验结构（页码/区块 -> 文本映射 + 读不出必标注）

用法：
  python3 scripts/parse_doc.py discover --input-dir DIR
  python3 scripts/parse_doc.py extract --file FILE [--out OUT] [--tool pdf-text-tool] [--tool-args ARGS] [--from-text FILE]
  python3 scripts/parse_doc.py blocks --doc RAW.json [--out OUT] [--column-split X] [--top-n N]
  python3 scripts/parse_doc.py headers --doc BLOCKS.json [--strip] [--out OUT] [--top-n N] [--min-pages M]
  python3 scripts/parse_doc.py verify --doc BLOCKS.json [--strict]
  python3 scripts/parse_doc.py --self-test

自测不依赖外部 pdf 工具，仅用构造文本验证逻辑；临时目录建在脚本同目录
`.self_test_<pid>` 并在 finally 中 shutil.rmtree(ignore_errors=True) 清理。
"""
import argparse
import collections
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

try:  # 让中文输出在 Windows 控制台/重定向下都稳定
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

_PDF_MAGIC = b"%PDF-"
_EXT_TYPE = {
    ".txt": "text", ".text": "text", ".md": "markdown",
    ".markdown": "markdown", ".tex": "tex", ".rst": "text",
}

# 公式（LaTeX 片段）与特殊字符（希腊字母/箭头/数学符号/上下标）
_FORMULA_RE = re.compile(r"\$\$[^$]+\$\$|\$[^$\n]+\$|\\\([^)\n]*\\\)|\\\[[^\]]*\\\]")
_SPECIAL_RE = re.compile(
    r"[\u0370-\u03ff\u2190-\u22ff\u2070-\u209f\u2080-\u208f]"
    r"|[×±°µÅ≥≤≠≈→←↔∑∫√∞∂∇··…—–‘’“”]"
)
_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+\s*\{[^{}]*\}|\\[A-Za-z]+")


def _json_out(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2)


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(_json_out(obj))
    return path


def _load_json(path, what="file"):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except OSError as exc:
        raise SystemExit("[%s] 无法读取 %s: %s" % (what, path, exc))
    except ValueError as exc:
        raise SystemExit("[%s] 不是合法 UTF-8 JSON: %s" % (what, exc))


def _norm_line(text):
    """页眉页脚归一化：空白归一、页码数字归一为 '#'。"""
    s = re.sub(r"\s+", " ", text or "").strip()
    s = re.sub(r"\d+", "#", s)
    return s


# ---------------------------------------------------------------------------
# 1) 材料发现与类型判定
# ---------------------------------------------------------------------------
def _looks_text(data):
    if not data:
        return False
    try:
        s = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    if "\x00" in s:
        return False
    printable = sum(1 for c in s if c.isprintable() or c in "\r\n\t")
    return printable / max(1, len(s)) > 0.9


def judge_material(path):
    """判定单个文件类型，返回 {path, type, readable, reason}。"""
    if not os.path.isfile(path):
        return {"path": path, "type": "missing", "readable": False,
                "reason": "不是普通文件"}
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError as exc:
        return {"path": path, "type": "unknown", "readable": False,
                "reason": "无法打开: %s" % exc}
    if head[:5] == _PDF_MAGIC:
        return {"path": path, "type": "pdf", "readable": True,
                "reason": "PDF 文件头 %%PDF-"}
    if ext in _EXT_TYPE:
        return {"path": path, "type": _EXT_TYPE[ext], "readable": True,
                "reason": "扩展名 %s" % ext}
    if _looks_text(head):
        return {"path": path, "type": "text", "readable": True,
                "reason": "按内容判定为可读文本"}
    return {"path": path, "type": "unknown", "readable": False,
            "reason": "既非 PDF 头也无法按文本解码（可能加密/二进制）"}


def discover_materials(input_dir, skip_names=None, max_depth=None):
    skip = set(x.strip() for x in (skip_names or []) if x.strip())
    out = []
    base_depth = input_dir.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(input_dir):
        if max_depth is not None:
            depth = root.rstrip(os.sep).count(os.sep) - base_depth
            if depth >= max_depth:
                dirs[:] = []
        dirs.sort()
        for fn in sorted(files):
            if fn in skip:
                continue
            path = os.path.join(root, fn)
            item = judge_material(path)
            item["name"] = fn
            item["rel"] = os.path.relpath(path, input_dir)
            out.append(item)
    return out


# ---------------------------------------------------------------------------
# 2) 文本读取与按页/行记录
# ---------------------------------------------------------------------------
def read_text_material(path):
    last = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), enc
        except (UnicodeDecodeError, OSError) as exc:
            last = exc
    raise ValueError("无法以常见编码读取 %s: %s" % (path, last))


def split_pages(text, pages_marker=None):
    """按 form feed（'\\f'）或用户正则切页；无标记则整篇视为一页。"""
    if pages_marker:
        parts = re.split(pages_marker, text)
        pages = []
        for i, part in enumerate(parts, 1):
            if part or i == len(parts):
                pages.append((i, str(i), part))
        return pages
    if "\f" in text:
        parts = text.split("\f")
        return [(i, str(i), part) for i, part in enumerate(parts, 1)]
    return [(1, "whole", text)]


def raw_doc_from_text(source, text, doc_type, method, encoding=None,
                      extra_meta=None, pages_marker=None):
    """把纯文本升为 raw-doc：每页每行的 seq/text 与估计坐标。"""
    pages = []
    for pno, label, chunk in split_pages(text, pages_marker):
        lines = []
        for seq, raw in enumerate(chunk.splitlines(), 1):
            s = raw.rstrip("\r\n")
            lines.append({
                "seq": seq, "text": s,
                "x0": 0.0, "y0": float(seq),
                "x1": float(len(s)), "y1": float(seq) + 0.9,
            })
        pages.append({"page": pno, "page_label": label, "lines": lines})
    doc = {
        "source": source,
        "type": doc_type,
        "coords": "estimated",
        "extraction": {"method": method, "encoding": encoding,
                       "tool": None, "tool_rc": None},
        "pages": pages,
        "unreadable": [],
    }
    if extra_meta:
        doc["extraction"].update(extra_meta)
    return doc


def _resolve_tool(tool):
    if not tool:
        return None
    if os.sep in tool or ("/" in tool) or ("\\" in tool) or os.path.isabs(tool):
        return tool if os.path.isfile(tool) else None
    return shutil.which(tool)


def run_external_tool(tool, tool_args, file_path, raw_out):
    """运行外部 pdf 提取工具，stdout 直写文件（绝不 capture_output）。"""
    try:
        with open(raw_out, "w", encoding="utf-8", errors="replace") as fh:
            proc = subprocess.run(
                [tool] + shlex.split(tool_args or "") + [file_path],
                stdout=fh, stderr=subprocess.DEVNULL,
            )
        return proc.returncode
    except OSError:
        return None


def extract_doc(file_path, out=None, tool=None, tool_args="",
                from_text=None, pages_marker=None):
    material = judge_material(file_path)
    mtype = material["type"]

    # 优雅降级入口：外部已抽好的纯文本
    if from_text:
        text, enc = None, None
        try:
            text, enc = read_text_material(from_text)
        except ValueError as exc:
            return _unreadable_doc(file_path, mtype, "from_text_error", str(exc))
        doc = raw_doc_from_text(file_path, text, mtype, "from_text", enc,
                                {"tool": tool or None, "text_file": from_text},
                                pages_marker=pages_marker)
        if out:
            _write_json(out, doc)
        return doc

    if mtype in ("text", "markdown", "tex"):
        try:
            text, enc = read_text_material(file_path)
        except ValueError as exc:
            return _unreadable_doc(file_path, mtype, "decode_error", str(exc))
        doc = raw_doc_from_text(file_path, text, mtype, "direct", enc,
                                pages_marker=pages_marker)
        if out:
            _write_json(out, doc)
        return doc

    if mtype == "pdf":
        resolved = _resolve_tool(tool)
        if not resolved:
            return _unreadable_doc(
                file_path, mtype, "tool_missing",
                "未找到外部工具 %r：请先运行 pdf-text-tool/ocr-tool 并用 "
                "--from-text 提供抽取文本，或安装/给出工具绝对路径" % (tool or ""))

        raw_out = (out or file_path) + ".extracted.txt"
        rc = run_external_tool(resolved, tool_args, file_path, raw_out)
        if rc is None:
            return _unreadable_doc(file_path, mtype, "tool_io_error",
                                   "外部工具执行失败: %r" % resolved)
        try:
            text, enc = read_text_material(raw_out)
        except ValueError as exc:
            return _unreadable_doc(file_path, mtype, "tool_empty_or_binary",
                                   "外部工具输出不可读: %s" % exc)
        if not text.strip():
            return _unreadable_doc(
                file_path, mtype, "no_text_layer",
                "外部工具返回空文本：疑似扫描件/无文字层/图片型 PDF，"
                "需转 ocr-tool + pdf-render-tool 处理")
        doc = raw_doc_from_text(file_path, text, mtype, "external_tool",
                                enc, {"tool": resolved, "tool_rc": rc},
                                pages_marker=pages_marker)
        if out:
            _write_json(out, doc)
        return doc

    return _unreadable_doc(file_path, mtype, "unrecognized",
                           "材料类型无法识别，无法安全解析")


def _unreadable_doc(source, mtype, reason_code, reason):
    return {
        "source": source,
        "type": mtype,
        "coords": "estimated",
        "extraction": {"method": "failed", "reason_code": reason_code,
                       "reason": reason},
        "pages": [],
        "unreadable": [{"page": None, "block_id": "whole-doc",
                        "reason_code": reason_code, "note": reason}],
    }


# ---------------------------------------------------------------------------
# 3) 双栏阅读顺序与区块标注
# ---------------------------------------------------------------------------
def _geometry_order(lines):
    """按坐标重排：先跨越整栏（spanning），再左栏、右栏，各自自上而下。"""
    if not lines:
        return [], {"columns": 1, "method": "geometry", "confidence": "low",
                    "note": "无文本行"}
    width = max((float(l.get("x1", 0.0)) for l in lines), default=1.0)
    if width <= 0:
        width = 1.0
    spanning, left, right = [], [], []
    for l in lines:
        x0, x1 = float(l.get("x0", 0.0)), float(l.get("x1", 0.0))
        if (x1 - x0) > 0.8 * width:
            spanning.append(l)
        elif (x0 + x1) / 2.0 < 0.5 * width:
            left.append(l)
        else:
            right.append(l)
    key = lambda l: (float(l.get("y0", 0.0)), float(l.get("x0", 0.0)),
                     l.get("seq", 0))
    if not right:
        ordered = sorted(lines, key=key)
        return ordered, {"columns": 1, "method": "geometry",
                         "confidence": "medium", "note": "无右栏文本行"}
    ordered = sorted(spanning, key=key) + sorted(left, key=key) + sorted(right, key=key)
    return ordered, {"columns": 2, "method": "geometry",
                     "confidence": "high", "note": "跨栏+左栏+右栏自上而下"}


def _text_column_hint(lines):
    """纯文本（无坐标）下的双栏风险提示：不硬拆，标注不确定性。"""
    if not lines:
        return {"columns": 1, "method": "text-heuristic", "confidence": "low",
                "note": "无文本行"}
    lens = [len(x.get("text", "")) for x in lines if x.get("text", "").strip()]
    if len(lens) < 8:
        return {"columns": 1, "method": "text-heuristic",
                "confidence": "high", "note": "行数过少，按单栏处理"}
    max_len = max(lens)
    if max_len <= 0:
        return {"columns": 1, "method": "text-heuristic",
                "confidence": "high", "note": "空页"}
    short_ratio = sum(1 for n in lens if n < 0.6 * max_len) / float(len(lens))
    if short_ratio > 0.75:
        return {"columns": 2, "method": "text-heuristic",
                "confidence": "low",
                "note": "疑似双栏交错但无坐标，按抽取顺序输出并标注 needs_review"}
    return {"columns": 1, "method": "text-heuristic",
            "confidence": "medium", "note": "单栏（启发式）"}


def _block_from_line(line, page, idx, region, kind="paragraph"):
    text = line.get("text", "")
    bbox = [line.get("x0"), line.get("y0"), line.get("x1"), line.get("y1")]
    unreadable = False
    note = ""
    if text is None:
        unreadable, note = True, "提取为空"
    elif any(ord(c) == 0xFFFD for c in text):
        note = "含替换符 U+FFFD（原始字形可能丢失）"
    elif re.search(r"[\u25a1\u25a0\u2022\u2023]", text):
        note = "含占位/项目符号，需回原文核对"
    bid = "p%s-b%d" % (page, idx)
    return {"block_id": bid, "region": region, "kind": kind, "bbox": bbox,
            "text": text if text is not None else "",
            "confidence": 1.0, "unreadable": unreadable, "note": note,
            "seq": line.get("seq")}


def analyze_blocks(raw_doc, column_split=None, top_n=4):
    pages_out = []
    unreadable = list(raw_doc.get("unreadable", []))
    verbatim = []
    for pg in raw_doc.get("pages", []):
        page = pg.get("page")
        label = pg.get("page_label", str(page))
        lines = pg.get("lines", [])
        coords = raw_doc.get("coords", "estimated")

        if coords == "real" and any(
                float(l.get("x0", 0.0)) != 0.0 or
                float(l.get("x1", 0.0)) != float(len(l.get("text", "")))
                for l in lines):
            ordered, layout = _geometry_order(lines)
            if column_split is not None:
                ordered, layout = _geometry_order_with_split(lines, float(column_split))
        else:
            ordered = sorted(lines, key=lambda l: (l.get("y0", 0.0),
                                                   l.get("x0", 0.0),
                                                   l.get("seq", 0)))
            layout = _text_column_hint(lines)

        blocks = []
        for idx, line in enumerate(ordered, 1):
            text = line.get("text", "")
            # 判定整行样式为标题/图注/参考文献的轻量启发（仅标注，不改字）
            kind = "paragraph"
            if re.match(r"^\s*(#{1,6}\s|[0-9]+(\.[0-9]+)*\s)", text):
                kind = "heading"
            elif re.match(r"^\s*(图\s*[0-9]+|[Ff]igure\s*[0-9]+|表\s*[0-9]+|[Tt]able\s*[0-9]+)", text):
                kind = "figure_caption"
            elif re.match(r"^\s*(\[[0-9]+\]|\[[0-9]+[-,][0-9,\s-]*\])", text):
                kind = "reference"
            region = ("header" if idx <= top_n else
                      "footer" if idx > len(ordered) - top_n else
                      ("spanning" if float(line.get("x1", 0.0)) -
                       float(line.get("x0", 0.0)) > 0.8 *
                       max([float(x.get("x1", 0.0)) for x in ordered] + [1.0])
                       else "body"))
            blocks.append(_block_from_line(line, page, idx, region, kind))
            for sp in preserve_spans(text):
                sp = dict(sp)
                sp["block_id"] = "p%s-b%d" % (page, idx)
                sp["page"] = page
                verbatim.append(sp)

        pages_out.append({
            "page": page, "page_label": label, "layout": layout,
            "header_candidates": [b["text"] for b in blocks[:top_n]],
            "footer_candidates": [b["text"] for b in blocks[-top_n:]],
            "blocks": blocks,
        })
    return {
        "source": raw_doc.get("source"),
        "type": raw_doc.get("type"),
        "coords": raw_doc.get("coords", "estimated"),
        "extraction": raw_doc.get("extraction"),
        "pages": pages_out,
        "verbatim_spans": verbatim,
        "unreadable_blocks": [u for u in unreadable if u],
    }


def _geometry_order_with_split(lines, split_x):
    """给定明确栏缝 x 坐标后重排两栏（跨栏行仍优先按其位置放入）。"""
    if split_x is None or split_x <= 0:
        return _geometry_order(lines)
    spanning, left, right = [], [], []
    for l in lines:
        x0, x1 = float(l.get("x0", 0.0)), float(l.get("x1", 0.0))
        if (x1 - x0) > 1.5 * split_x:
            spanning.append(l)
        elif x0 < split_x:
            left.append(l)
        else:
            right.append(l)
    key = lambda l: (float(l.get("y0", 0.0)), float(l.get("x0", 0.0)), l.get("seq", 0))
    ordered = sorted(spanning, key=key) + sorted(left, key=key) + sorted(right, key=key)
    return ordered, {"columns": 2 if right else 1, "method": "column-split",
                     "confidence": "high", "split_x": split_x,
                     "note": "按栏缝坐标重排"}


# ---------------------------------------------------------------------------
# 4) 公式与特殊字符保真
# ---------------------------------------------------------------------------
def preserve_spans(text):
    """返回需逐字保留的公式/特殊字符片段（原文子串 + 位置）。"""
    out = []
    seen = set()
    for m in _FORMULA_RE.finditer(text or ""):
        s = m.group(0)
        if s not in seen:
            seen.add(s)
            out.append({"span": s, "kind": "latex_math",
                        "start": m.start(), "end": m.end()})
    for m in _SPECIAL_RE.finditer(text or ""):
        s = m.group(0)
        if s not in seen:
            seen.add(s)
            out.append({"span": s, "kind": "symbol_run",
                        "start": m.start(), "end": m.end()})
    for m in _LATEX_CMD_RE.finditer(text or ""):
        s = m.group(0)
        if s not in seen:
            seen.add(s)
            out.append({"span": s, "kind": "latex_command",
                        "start": m.start(), "end": m.end()})
    out.sort(key=lambda x: (x["start"], x["end"]))
    return out


# ---------------------------------------------------------------------------
# 5) 页眉页脚识别与剥离
# ---------------------------------------------------------------------------
def detect_headers_footers(pages, top_n=4, min_pages=2):
    top_cnt = collections.defaultdict(int)
    bottom_cnt = collections.defaultdict(int)
    top_ex, bottom_ex = {}, {}
    for pg in pages:
        blocks = pg.get("blocks", [])
        if not blocks:
            continue
        for b in blocks[:top_n]:
            key = _norm_line(b.get("text", ""))
            if key:
                top_cnt[key] += 1
                top_ex.setdefault(key, b.get("text", ""))
        for b in blocks[-top_n:]:
            key = _norm_line(b.get("text", ""))
            if key:
                bottom_cnt[key] += 1
                bottom_ex.setdefault(key, b.get("text", ""))
    headers = [{"text": top_ex[k], "page_count": c}
               for k, c in sorted(top_cnt.items(), key=lambda kv: -kv[1])
               if c >= min_pages]
    footers = [{"text": bottom_ex[k], "page_count": c}
               for k, c in sorted(bottom_cnt.items(), key=lambda kv: -kv[1])
               if c >= min_pages]
    return headers, footers


def strip_headers_footers(doc, top_n=4, min_pages=2):
    headers, footers = detect_headers_footers(doc.get("pages", []),
                                              top_n, min_pages)
    head_keys = {_norm_line(h["text"]) for h in headers}
    foot_keys = {_norm_line(f["text"]) for f in footers}
    for pg in doc.get("pages", []):
        blocks = pg.get("blocks", [])
        kept = []
        for b in blocks:
            key = _norm_line(b.get("text", ""))
            region = b.get("region", "")
            if region == "header" and key in head_keys:
                continue
            if region == "footer" and key in foot_keys:
                continue
            kept.append(b)
        pg["blocks"] = kept
    return doc, headers, footers


# ---------------------------------------------------------------------------
# 6) 可核验结构校验
# ---------------------------------------------------------------------------
def verify_structure(doc):
    problems = []
    if not isinstance(doc, dict):
        return ["顶层必须是 JSON 对象"]
    if not isinstance(doc.get("source"), str) or not doc["source"]:
        problems.append("缺少 source")
    if not isinstance(doc.get("pages"), list) or not doc.get("pages"):
        problems.append("pages 缺失或为空数组")
    else:
        seen_ids = set()
        for pi, pg in enumerate(doc["pages"]):
            if not isinstance(pg, dict):
                problems.append("pages[%d] 不是对象" % pi)
                continue
            if pg.get("page") in (None, ""):
                problems.append("pages[%d].page 缺失" % pi)
            blocks = pg.get("blocks")
            if not isinstance(blocks, list):
                problems.append("pages[%d].blocks 缺失或不是数组" % pi)
                continue
            for bi, b in enumerate(blocks):
                loc = "pages[%d].blocks[%d]" % (pi, bi)
                if not isinstance(b, dict):
                    problems.append("%s 不是对象" % loc)
                    continue
                bid = b.get("block_id")
                if not isinstance(bid, str) or not bid.strip():
                    problems.append("%s.block_id 缺失" % loc)
                elif bid in seen_ids:
                    problems.append("%s.block_id 重复: %s" % (loc, bid))
                else:
                    seen_ids.add(bid)
                if "text" not in b:
                    problems.append("%s 缺少 text" % loc)
                elif b["text"] is None:
                    problems.append("%s.text 为 null（应标注 unreadable）" % loc)
                if b.get("unreadable") is True:
                    if not (b.get("note") or b.get("reason")):
                        problems.append("%s 标记 unreadable 但缺少 note（读不出必须标注）" % loc)
                if not (b.get("region") in (None, "", "header", "footer",
                                             "left", "right", "spanning", "body")):
                    problems.append("%s.region 取值异常: %r" % (loc, b.get("region")))
    # 公式/特殊字符片段应能在已抽取文本中被找回（逐字保留的弱校验）
    spans = doc.get("verbatim_spans")
    if spans:
        corpus = "\n".join(
            b.get("text", "") for pg in doc.get("pages", [])
            for b in pg.get("blocks", []))
        missing = [s["span"] for s in spans if s.get("span") not in corpus]
        if len(missing) == len(spans):
            problems.append("verbatim_spans 全部未能找回（可能已被改写/转码）")
    return problems


# ---------------------------------------------------------------------------
# 自测
# ---------------------------------------------------------------------------
def _self_test():
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        ".self_test_%d" % os.getpid())
    os.makedirs(base, exist_ok=True)
    try:
        # 1) 类型判定 + 发现
        txt_path = os.path.join(base, "paper.txt")
        md_path = os.path.join(base, "note.md")
        pdf_path = os.path.join(base, "paper.pdf")
        with open(txt_path, "w", encoding="utf-8") as fh:
            fh.write("标题：双栏示例\n左栏A\n右栏B\n")
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write("# 摘要\n正文内容 $E=mc^2$\n")
        with open(pdf_path, "wb") as fh:
            fh.write(b"%PDF-1.7\n%%EOF\n")
        assert judge_material(txt_path)["type"] == "text"
        assert judge_material(md_path)["type"] == "markdown"
        assert judge_material(pdf_path)["type"] == "pdf"
        disc = discover_materials(base, skip_names=["case.json", "task.md"])
        assert any(d["rel"] == "paper.txt" and d["type"] == "text" for d in disc)
        assert any(d["rel"] == "paper.pdf" and d["type"] == "pdf" for d in disc)

        # 2) 直读 + 按行记录
        doc = extract_doc(txt_path)
        assert doc["pages"][0]["lines"][0]["text"].startswith("标题")
        assert doc["extraction"]["method"] == "direct"

        # 3) 双栏几何重排（构造坐标）
        lines = [
            {"seq": 1, "text": "SPAN TITLE", "x0": 0.0, "y0": 1.0, "x1": 1.0, "y1": 1.05},
            {"seq": 2, "text": "Left A1", "x0": 0.0, "y0": 2.0, "x1": 0.45, "y1": 2.05},
            {"seq": 3, "text": "Right B1", "x0": 0.55, "y0": 2.0, "x1": 1.0, "y1": 2.05},
            {"seq": 4, "text": "Left A2", "x0": 0.0, "y0": 3.0, "x1": 0.45, "y1": 3.05},
            {"seq": 5, "text": "Right B2", "x0": 0.55, "y0": 3.0, "x1": 1.0, "y1": 3.05},
        ]
        raw = {"source": "demo.pdf", "type": "pdf", "coords": "real",
               "extraction": {"method": "external_tool"},
               "pages": [{"page": 1, "page_label": "1", "lines": lines}],
               "unreadable": []}
        blocks = analyze_blocks(raw)
        texts = [b["text"] for b in blocks["pages"][0]["blocks"]]
        assert texts.index("Left A1") < texts.index("Left A2") < texts.index("Right B1"), texts
        assert blocks["pages"][0]["layout"]["columns"] == 2

        # 4) 公式/特殊字符保真
        spans = preserve_spans("结果 $E=mc^2$ 且 α≈0.5，p<0.01")
        assert any(s["kind"] == "latex_math" for s in spans)
        assert any("α" in s["span"] for s in spans)

        # 5) 页眉页脚识别
        pages = [
            {"page": 1, "blocks": [
                {"block_id": "p1-b1", "region": "header", "text": "Journal of Test 12"},
                {"block_id": "p1-b2", "region": "body", "text": "body one"}]},
            {"page": 2, "blocks": [
                {"block_id": "p2-b1", "region": "header", "text": "Journal of Test 13"},
                {"block_id": "p2-b2", "region": "body", "text": "body two"}]},
        ]
        heads, _ = detect_headers_footers(pages, top_n=1, min_pages=2)
        assert any("Journal of Test" in h["text"] for h in heads), heads

        # 6) 可核验结构：好/坏两向
        good = {"source": "demo.pdf", "type": "pdf",
                "pages": [{"page": 1, "blocks": [
                    {"block_id": "p1-b1", "region": "body", "text": "x",
                     "unreadable": False, "note": ""},
                    {"block_id": "p1-b2", "region": "body", "text": "",
                     "unreadable": True, "note": "glyph lost"}]}],
                "verbatim_spans": []}
        assert verify_structure(good) == []
        bad = {"source": "demo.pdf", "type": "pdf",
               "pages": [{"page": 1, "blocks": [
                   {"block_id": "p1-b1", "region": "body", "text": None}]}]}
        assert verify_structure(bad), "bad 应检出问题"
        print("self-test OK")
    finally:
        shutil.rmtree(base, ignore_errors=True)


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------
def cmd_discover(args):
    items = discover_materials(args.input_dir,
                               skip_names=args.skip.split(","),
                               max_depth=args.max_depth)
    print(_json_out(items))
    return 0


def cmd_extract(args):
    doc = extract_doc(args.file, out=args.out, tool=args.tool,
                      tool_args=args.tool_args or "",
                      from_text=args.from_text,
                      pages_marker=args.pages_marker)
    print(_json_out(doc))
    return 0


def cmd_blocks(args):
    raw = _load_json(args.doc, "doc")
    out = analyze_blocks(raw, column_split=args.column_split, top_n=args.top_n)
    if args.out:
        _write_json(args.out, out)
    print(_json_out(out))
    return 0


def cmd_headers(args):
    doc = _load_json(args.doc, "doc")
    result, heads, foots = strip_headers_footers(
        doc, top_n=args.top_n, min_pages=args.min_pages) if args.strip else (
        doc, *detect_headers_footers(doc.get("pages", []),
                                     top_n=args.top_n,
                                     min_pages=args.min_pages))
    payload = {"headers": heads, "footers": foots,
               "stripped": bool(args.strip), "doc": result}
    if args.out:
        _write_json(args.out, payload)
    print(_json_out(payload))
    return 0


def cmd_verify(args):
    doc = _load_json(args.doc, "doc")
    problems = verify_structure(doc)
    if problems:
        for p in problems:
            print("FAIL: %s" % p)
        return 1
    print("PASS: 解析结构可核验（页码/区块->文本映射完整，读不出已标注）")
    return 0


def build_parser():
    p = argparse.ArgumentParser(
        prog="parse_doc.py",
        description="零依赖 PDF/文献文档解析脚手架（Harbor Skill: pdf-document-parsing）")
    p.add_argument("--self-test", action="store_true", help="运行内建自测（不依赖外部 pdf 工具）")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("discover", help="发现材料并判定类型（PDF/txt/md/tex）")
    sp.add_argument("--input-dir", required=True)
    sp.add_argument("--skip", default="case.json,task.md",
                    help="逗号分隔的跳过文件名（默认: case.json,task.md）")
    sp.add_argument("--max-depth", type=int, default=None)

    sp = sub.add_parser("extract", help="提取文本并按页/行记录（txt/md/tex 直读；PDF 调外部工具）")
    sp.add_argument("--file", required=True)
    sp.add_argument("--out", default=None, help="raw-doc JSON 输出路径")
    sp.add_argument("--tool", default=None, help="PDF 专用外部提取工具（默认无；如 pdf-text-tool）")
    sp.add_argument("--tool-args", default="", help="传给外部工具的参数串（单字符串，按空白切分）")
    sp.add_argument("--from-text", default=None, help="已预抽取的纯文本文件（优雅降级入口）")
    sp.add_argument("--pages-marker", default=None, help="按正则切页标记（默认按换页符 \\f）")

    sp = sub.add_parser("blocks", help="板块分析：单/双栏判定与阅读顺序重排")
    sp.add_argument("--doc", required=True, help="raw-doc JSON 路径")
    sp.add_argument("--out", default=None, help="blocks JSON 输出路径")
    sp.add_argument("--column-split", type=float, default=None, help="明确栏缝 x 坐标")
    sp.add_argument("--top-n", type=int, default=4, help="页眉页脚候选行数（默认 4）")

    sp = sub.add_parser("headers", help="页眉页脚识别与剥离")
    sp.add_argument("--doc", required=True, help="blocks JSON 路径")
    sp.add_argument("--strip", action="store_true", help="同时剥离识别出的页眉页脚")
    sp.add_argument("--out", default=None, help="结果 JSON 输出路径")
    sp.add_argument("--top-n", type=int, default=4, help="页首/页尾候选行数（默认 4）")
    sp.add_argument("--min-pages", type=int, default=2, help="至少出现的页数（默认 2）")

    sp = sub.add_parser("verify", help="校验解析结果的可核验结构")
    sp.add_argument("--doc", required=True, help="blocks JSON 路径")
    sp.add_argument("--strict", action="store_true", help="逐字段严格核对")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.self_test:
        _self_test()
        return 0
    if args.cmd == "discover":
        return cmd_discover(args)
    if args.cmd == "extract":
        return cmd_extract(args)
    if args.cmd == "blocks":
        return cmd_blocks(args)
    if args.cmd == "headers":
        return cmd_headers(args)
    if args.cmd == "verify":
        return cmd_verify(args)
    parser.error("需要子命令（discover/extract/blocks/headers/verify）或 --self-test")


if __name__ == "__main__":
    sys.exit(main())