#!/usr/bin/env python3
"""零依赖 Harbor 契约验收器。

核对 /app/output/result.json 是否满足提交硬契约的通用要求，并在提供
/input/case.json 时校验 case_id 一致性与 output_contract 字段保真。

用法：
  python verify_contract.py --input /input/case.json --output /app/output/result.json
  python verify_contract.py --input /input/case.json --output /app/output/result.json --strict
  python verify_contract.py --self-test

退出码：0 通过；1 未通过；2 参数或文件错误。
"""

import argparse
import json
import os
import sys

_STATUS_ALLOWED = {"ok", "partial", "error", "failed", "pending", "skipped"}


def _load_json(path, what="file"):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except OSError as exc:
        raise SystemExit("[%s] 无法读取 %s: %s" % (what, path, exc))
    except ValueError as exc:
        raise SystemExit("[%s] 不是合法 UTF-8 JSON: %s" % (what, exc))


def _fail(problems):
    for p in problems:
        print("FAIL: %s" % p)
    return 1


def verify(output_path, input_path=None, strict=False):
    problems = []

    if not os.path.exists(output_path):
        return _fail(["缺少输出文件: %s" % output_path])

    result = _load_json(output_path, "output")

    if not isinstance(result, dict):
        return _fail(["result.json 顶层必须是 JSON 对象"])

    # 1) case_id：必填、非空字符串
    case_id = result.get("case_id")
    if not isinstance(case_id, str) or not case_id.strip():
        problems.append("result.case_id 缺失或不是非空字符串")
    elif case_id != case_id.strip():
        problems.append("result.case_id 带有首尾空白")

    # 2) status：必填、取值受控
    status = result.get("status")
    if not isinstance(status, str) or status not in _STATUS_ALLOWED:
        problems.append("result.status 必须是 %s 之一" % sorted(_STATUS_ALLOWED))

    # 3) sources：必须是 list
    if not isinstance(result.get("sources"), list):
        problems.append("result.sources 必须是 list")

    # 4) uncertainty：必填
    if result.get("uncertainty") is None:
        problems.append("result.uncertainty 缺失")

    # 5) change_records：必须是 list
    if not isinstance(result.get("change_records"), list):
        problems.append("result.change_records 必须是 list")

    # 6) 与输入对齐
    if input_path and os.path.exists(input_path):
        case = _load_json(input_path, "input")
        if isinstance(case, dict):
            want_id = case.get("case_id")
            if want_id and case_id != want_id:
                problems.append("case_id 不一致: result=%r, input=%r" % (case_id, want_id))
            contract = case.get("output_contract")
            if isinstance(contract, dict):
                missing = [k for k in contract if k not in result]
                if missing:
                    problems.append("未保留 output_contract 字段: %s" % missing)
            elif strict and contract is not None:
                problems.append("output_contract 不是对象，无法核对")

    if problems:
        return _fail(problems)

    print("PASS: result.json 通过通用契约校验")
    return 0


def _self_test():
    import shutil

    base = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        ".self_test_%d" % os.getpid())
    os.makedirs(base, exist_ok=True)
    try:
        case = {
            "case_id": "demo-case-001",
            "output_contract": {"answer": "str", "confidence": "number"},
        }
        case_path = os.path.join(base, "case.json")

        good = {
            "case_id": "demo-case-001",
            "status": "ok",
            "sources": [],
            "uncertainty": "low",
            "change_records": [],
            "answer": "...",
            "confidence": 0.9,
        }
        good_path = os.path.join(base, "good.json")

        bad = {"case_id": "", "status": "weird"}
        bad_path = os.path.join(base, "bad.json")

        with open(case_path, "w", encoding="utf-8") as fh:
            json.dump(case, fh, ensure_ascii=False)
        with open(good_path, "w", encoding="utf-8") as fh:
            json.dump(good, fh, ensure_ascii=False)
        with open(bad_path, "w", encoding="utf-8") as fh:
            json.dump(bad, fh, ensure_ascii=False)

        ok = verify(good_path, case_path) == 0
        nok = verify(bad_path, case_path) != 0
        if not (ok and nok):
            print("self-test FAILED (ok=%s, nok=%s)" % (ok, nok))
            return 1
    finally:
        shutil.rmtree(base, ignore_errors=True)

    print("self-test OK")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="零依赖 Harbor 契约验收器")
    parser.add_argument("--input", help="/input/case.json 路径（可选）")
    parser.add_argument("--output", default="/app/output/result.json",
                        help="/app/output/result.json 路径")
    parser.add_argument("--strict", action="store_true", help="开启 output_contract 严格核对")
    parser.add_argument("--self-test", action="store_true", help="运行内建自测")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()
    return verify(args.output, args.input, args.strict)


if __name__ == "__main__":
    sys.exit(main())