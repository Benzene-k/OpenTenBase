#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
opentenbase_ctl status 集群巡检小工具（只读，不连库、不连主机）

用途
    读取一份 `opentenbase_ctl status` 的文本输出（固定版本 v5.21.8 的格式），
    解析出实例信息与每个节点的状态，按固定规则判定异常，输出一份简短报告。

用法
    python3 cluster_check.py samples/status_normal.txt
    python3 cluster_check.py samples/status_abnormal.txt --json
    python3 cluster_check.py --centralized samples/status_centralized.txt
    cat status.txt | python3 cluster_check.py -

退出码
    0 = 巡检通过（无 ERROR/WARN）
    1 = 发现异常（有 ERROR 或 WARN）
    2 = 输入无法解析（不是 opentenbase_ctl status 的输出）

判断规则（写在代码里，也写在 README 里，方便人工复核）
    R1 节点状态：明细行状态不是 Running -> 异常。Stopped 记 ERROR，Unknown 记 WARN。
    R2 汇总一致性：明细行统计结果必须与 "[Result] Total/Running/Stopped/Unknown" 一致，
       不一致记 WARN（说明输出被截断、被手工改过，或工具版本格式变了）。
    R3 角色完整性：分布式模式下 GTM / CN / DN 三类节点都至少要有 1 个，缺任一类记 ERROR。
       集中式（centralized）模式没有独立 GTM，用 --centralized 跳过 GTM 检查。
    R4 节点标识：同一 (节点名, 地址) 出现两次记 ERROR（重复行，报告不可信）。
"""

import argparse
import json
import re
import sys

# 固定版本 v5.21.8 的样例文本格式，见 contrib/opentenbase_ctl/README.md
RE_NODE = re.compile(r"^Node\s+(?P<name>[A-Za-z0-9_\-]+)\((?P<addr>[^)]+)\)\s+is\s+(?P<state>[A-Za-z]+)\s*$")
RE_RESULT = re.compile(
    r"^\[Result\]\s*Total:\s*(?P<total>\d+),\s*Running:\s*(?P<running>\d+),"
    r"\s*Stopped:\s*(?P<stopped>\d+),\s*Unknown:\s*(?P<unknown>\d+)"
)
RE_INSTANCE = re.compile(r"^Instance name:\s*(?P<name>\S+)")
RE_VERSION = re.compile(r"^Version:\s*(?P<version>\S+)")

ROLE_NAMES = {"gtm": "GTM（全局事务管理）", "cn": "CN（协调节点）", "dn": "DN（数据节点）"}


def role_of(node_name):
    """从节点名前缀判断角色：gtm0001 -> gtm, cn0001 -> cn, dn0001 -> dn。"""
    lowered = node_name.lower()
    for prefix in ("gtm", "cn", "dn"):
        if lowered.startswith(prefix):
            return prefix
    return "other"


def parse(text):
    """把 status 文本解析成结构化数据；解析不出任何节点时返回 None。"""
    instance = {"name": None, "version": None}
    nodes = []
    result_line = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("----") or line.startswith("======="):
            continue

        m = RE_INSTANCE.match(line)
        if m:
            instance["name"] = m.group("name")
            continue
        m = RE_VERSION.match(line)
        if m:
            instance["version"] = m.group("version")
            continue
        m = RE_NODE.match(line)
        if m:
            nodes.append(
                {
                    "name": m.group("name"),
                    "addr": m.group("addr"),
                    "state": m.group("state"),
                    "role": role_of(m.group("name")),
                }
            )
            continue
        m = RE_RESULT.match(line)
        if m:
            result_line = {
                "Total": int(m.group("total")),
                "Running": int(m.group("running")),
                "Stopped": int(m.group("stopped")),
                "Unknown": int(m.group("unknown")),
            }

    if not nodes:
        return None
    return {"instance": instance, "nodes": nodes, "reported": result_line}


def inspect(parsed, centralized=False):
    """按 R1-R4 规则检查，返回 (findings, actual_counts)。"""
    nodes = parsed["nodes"]
    findings = []

    actual = {"Total": len(nodes), "Running": 0, "Stopped": 0, "Unknown": 0}

    # R1 节点状态
    for node in nodes:
        actual[node["state"]] = actual.get(node["state"], 0) + 1
        if node["state"] == "Running":
            continue
        if node["state"] == "Stopped":
            findings.append(
                {
                    "rule": "R1",
                    "level": "ERROR",
                    "node": node["name"],
                    "addr": node["addr"],
                    "msg": "节点已停止，进程未运行",
                    "action": "用 opentenbase_ctl start -n %s 拉起，并查看该节点 pg_log 最后 50 行确认停止原因" % node["name"],
                }
            )
        elif node["state"] == "Unknown":
            findings.append(
                {
                    "rule": "R1",
                    "level": "WARN",
                    "node": node["name"],
                    "addr": node["addr"],
                    "msg": "状态未知，拿不到节点信息（常见于主机不可达或 SSH 账号/端口不对）",
                    "action": "先 ssh 到该主机验证连通性与 opentenbase 账号，再重跑 status",
                }
            )
        else:
            findings.append(
                {
                    "rule": "R1",
                    "level": "WARN",
                    "node": node["name"],
                    "addr": node["addr"],
                    "msg": "非预期状态 %s" % node["state"],
                    "action": "确认工具版本与节点实际进程状态",
                }
            )

    # R2 汇总一致性
    reported = parsed["reported"]
    if reported is None:
        findings.append(
            {
                "rule": "R2",
                "level": "WARN",
                "node": "-",
                "addr": "-",
                "msg": "缺少 [Result] 汇总行，无法交叉核对",
                "action": "确认 status 输出没有被截断（例如未加 | head）",
            }
        )
    else:
        mismatch = {k: (reported[k], actual.get(k, 0)) for k in reported if reported[k] != actual.get(k, 0)}
        if mismatch:
            detail = "，".join("%s 报告 %d / 实际 %d" % (k, v[0], v[1]) for k, v in mismatch.items())
            findings.append(
                {
                    "rule": "R2",
                    "level": "WARN",
                    "node": "-",
                    "addr": "-",
                    "msg": "汇总行与明细不一致：" + detail,
                    "action": "输出可能被截断或手工改过，重跑一次 status -n <节点> 交叉确认",
                }
            )

    # R3 角色完整性
    present = {role_of(n["name"]) for n in nodes}
    required = ("cn", "dn") if centralized else ("gtm", "cn", "dn")
    for role in required:
        if role not in present:
            findings.append(
                {
                    "rule": "R3",
                    "level": "ERROR",
                    "node": "-",
                    "addr": "-",
                    "msg": "缺少 %s 节点" % ROLE_NAMES.get(role, role),
                    "action": "核对 config.ini 的 [gtm]/[coordinators]/[datanodes] 段与 install 日志",
                }
            )

    # R4 重复节点标识
    seen = set()
    for node in nodes:
        key = (node["name"], node["addr"])
        if key in seen:
            findings.append(
                {
                    "rule": "R4",
                    "level": "ERROR",
                    "node": node["name"],
                    "addr": node["addr"],
                    "msg": "同一 (节点名, 地址) 出现多次",
                    "action": "检查是否重复执行 status 拼接了多份输出",
                }
            )
        seen.add(key)

    return findings, actual


def _width(text):
    """中文按 2 列宽计算，保证终端里表格对齐。"""
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


def pad(text, width):
    return text + " " * max(0, width - _width(text))


def render(parsed, findings, actual, centralized=False):
    inst = parsed["instance"]
    lines = []
    lines.append("OpenTenBase 集群巡检报告")
    lines.append("=" * 46)
    lines.append("实例名称 : %s" % (inst["name"] or "（未解析到）"))
    lines.append("版本     : %s" % (inst["version"] or "（未解析到）"))
    lines.append("部署形态 : %s" % ("集中式（无独立 GTM）" if centralized else "分布式"))
    lines.append("节点总数 : %d  Running %d  Stopped %d  Unknown %d"
                 % (actual["Total"], actual.get("Running", 0), actual.get("Stopped", 0), actual.get("Unknown", 0)))
    lines.append("")

    lines.append("节点明细")
    lines.append("-" * 46)
    lines.append("%s%s%s%s%s" % (pad("角色", 8), pad("节点", 12), pad("地址", 22), pad("状态", 10), "结论"))
    for node in parsed["nodes"]:
        verdict = "正常" if node["state"] == "Running" else "异常"
        lines.append("%s%s%s%s%s" % (
            pad(node["role"].upper(), 8),
            pad(node["name"], 12),
            pad(node["addr"], 22),
            pad(node["state"], 10),
            verdict,
        ))
    lines.append("")

    errors = [f for f in findings if f["level"] == "ERROR"]
    warns = [f for f in findings if f["level"] == "WARN"]

    lines.append("检查结论")
    lines.append("-" * 46)
    if not findings:
        lines.append("通过：全部节点 Running，汇总行一致，角色齐全。（R1-R4 无告警）")
    else:
        lines.append("%d 条 ERROR，%d 条 WARN，共 %d 个异常点。" % (len(errors), len(warns), len(findings)))
        for idx, f in enumerate(findings, 1):
            lines.append("")
            lines.append("[%d] %s %s  %s" % (idx, f["level"], f["rule"], f["node"] if f["node"] != "-" else "集群级"))
            if f["addr"] != "-":
                lines.append("    地址: %s" % f["addr"])
            lines.append("    现象: %s" % f["msg"])
            lines.append("    建议: %s" % f["action"])

    lines.append("")
    lines.append("说明: 本报告只读取 status 文本，不连接数据库，也不修改任何节点。")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="解析 opentenbase_ctl status 样例文本并输出巡检报告（只读）"
    )
    parser.add_argument("path", help="status 文本文件路径，用 - 表示从标准输入读取")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出，便于二次处理")
    parser.add_argument("--centralized", action="store_true", help="集中式部署：跳过 GTM 角色检查")
    parser.add_argument("--strict", action="store_true", help="把 WARN 也当作失败（退出码 1）")
    args = parser.parse_args(argv)

    if args.path == "-":
        text = sys.stdin.read()
        source = "stdin"
    else:
        try:
            with open(args.path, "r", encoding="utf-8") as fh:
                text = fh.read()
            source = args.path
        except OSError as exc:
            print("读取输入失败: %s" % exc, file=sys.stderr)
            return 2

    parsed = parse(text)
    if parsed is None:
        print("输入无法解析：未找到任何 'Node xxx(host) is State' 行。", file=sys.stderr)
        print("请确认这是 opentenbase_ctl status 的完整输出（v5.21.8 格式）。", file=sys.stderr)
        return 2

    findings, actual = inspect(parsed, centralized=args.centralized)

    if args.json:
        payload = {
            "source": source,
            "instance": parsed["instance"],
            "centralized": args.centralized,
            "nodes": parsed["nodes"],
            "reported": parsed["reported"],
            "actual": actual,
            "findings": findings,
            "verdict": "pass" if not findings else "fail",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render(parsed, findings, actual, centralized=args.centralized))

    has_error = any(f["level"] == "ERROR" for f in findings)
    has_warn = any(f["level"] == "WARN" for f in findings)
    if has_error or (args.strict and has_warn):
        return 1
    return 1 if has_warn else 0


if __name__ == "__main__":
    sys.exit(main())
