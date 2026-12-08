# 数据库小工具 · 集群巡检 CLI

> 选题：**集群巡检 CLI** —— 解析一份固定版本的 `opentenbase_ctl status` 样例文本，指出异常节点。

本目录只有一个 Python 文件（标准库实现，无需 pip 安装任何依赖）和几份固定样例，
全部只读：不连数据库、不 SSH、不改任何节点，所以可以放心在课堂上反复跑。

```
07-cluster-check/
├── cluster_check.py            # 巡检工具（约 300 行，纯标准库）
├── README.md                   # 本文件：运行说明 + 核对记录
└── samples/
    ├── status_normal.txt       # 正常输入：6 节点全 Running（取自项目 README 原始样例）
    ├── status_abnormal.txt     # 异常输入：1 个 Stopped + 1 个 Unknown
    ├── status_centralized.txt  # 集中式部署：只有 CN/DN，没有独立 GTM
    └── status_malformed.txt    # 坏输入：根本不是 status 输出（命令行报错）
```

## 1. 输入：样例从哪里来

样例文本严格照抄项目自带的 `opentenbase_ctl status` 输出格式，
出处：`contrib/opentenbase_ctl/README.md`（"3、实例状态查看" 一节）。

原始样例长这样（`samples/status_normal.txt` 即此内容）：

```
 ------------- Instance status -----------  
Instance name: test_cluster01
Version: 5.21.8

 -------------- Node status --------------  
Node dn0001(172.16.32.23) is Running 
Node cn0001(172.16.32.23) is Running 
Node gtm0002(172.16.32.23) is Running 
Node gtm0001(172.16.32.34) is Running 
Node cn0001(172.16.32.34) is Running 
Node dn0001(172.16.32.34) is Running 
[Result] Total: 6, Running: 6, Stopped: 0, Unknown: 0
```

之所以选这份样例，是因为它有三个可解析的层次：实例级（实例名、版本）、
节点级（`Node <名字>(<地址>) is <状态>`）、汇总级（`[Result]` 那一行）。
三层互相能对照，工具才有"检查"而不只是"复述"的余地。

## 2. 处理：判断规则

规则写死在 `cluster_check.py` 顶部的注释里，也逐条对应代码，方便人工复核：

| 规则 | 检查什么 | 判定 | 依据 |
| --- | --- | --- | --- |
| R1 | 明细行状态是否 `Running` | `Stopped` → ERROR；`Unknown` → WARN；其它状态 → WARN | README："Running 代表运行状态，Stopped 代表节点已停止，Unknown 代表节点是未知状态，可能是服务器故障或 SSH 的账号不对" |
| R2 | 明细统计 vs `[Result]` 汇总行 | 不一致 → WARN | 汇总行由工具自己算，不一致说明输出被截断/改过/格式变了 |
| R3 | GTM / CN / DN 三类角色是否齐全 | 缺任一类 → ERROR | 分布式集群三类节点缺一不可；集中式没有独立 GTM，用 `--centralized` 跳过 |
| R4 | 同一 `(节点名, 地址)` 是否重复 | 重复 → ERROR | 同名前缀不同 IP 是正常的（样例里 `cn0001` 就出现在两台机），所以判重要带上地址 |

> 关于 R4 的判断口径：样例里 `cn0001` 在 172.16.32.23 和 172.16.32.34 各出现一次，
> 这是正常部署，不能按"同名即重复"报错。真正的重复是连地址都一样。

## 3. 输出：三种形态

- 默认：给人看的中文报告（实例信息 → 节点明细表 → 检查结论 → 逐条建议）
- `--json`：给脚本消费，字段含 `nodes` / `reported` / `actual` / `findings` / `verdict`
- 退出码：`0` 通过，`1` 有异常，`2` 输入解析不了（可直接接 CI 或告警）

## 4. 运行说明

环境：Python 3.8+（本机实测 Python 3.13.14，Windows Git Bash）。

```bash
cd 07-cluster-check

# 正常样例
python3 cluster_check.py samples/status_normal.txt

# 异常样例
python3 cluster_check.py samples/status_abnormal.txt

# 集中式部署（没有独立 GTM）
python3 cluster_check.py samples/status_centralized.txt --centralized

# 从管道读（例如把集群上的输出直接贴过来）
./opentenbase_ctl status | tee status.txt
python3 cluster_check.py - < status.txt

# 机器可读
python3 cluster_check.py samples/status_abnormal.txt --json
```

## 5. 核对记录（实际运行结果，非推导）

### 5.1 正常输入

`python3 cluster_check.py samples/status_normal.txt` → 退出码 **0**

```
OpenTenBase 集群巡检报告
==============================================
实例名称 : test_cluster01
版本     : 5.21.8
部署形态 : 分布式
节点总数 : 6  Running 6  Stopped 0  Unknown 0

节点明细
----------------------------------------------
角色    节点        地址                  状态      结论
DN      dn0001      172.16.32.23          Running   正常
CN      cn0001      172.16.32.23          Running   正常
GTM     gtm0002     172.16.32.23          Running   正常
GTM     gtm0001     172.16.32.34          Running   正常
CN      cn0001      172.16.32.34          Running   正常
DN      dn0001      172.16.32.34          Running   正常

检查结论
----------------------------------------------
通过：全部节点 Running，汇总行一致，角色齐全。（R1-R4 无告警）
```

### 5.2 异常输入

`python3 cluster_check.py samples/status_abnormal.txt` → 退出码 **1**

```
实例名称 : test_cluster01
版本     : 5.21.8
部署形态 : 分布式
节点总数 : 6  Running 4  Stopped 1  Unknown 1

节点明细
----------------------------------------------
角色    节点        地址                  状态      结论
DN      dn0001      172.16.32.23          Running   正常
CN      cn0001      172.16.32.23          Running   正常
GTM     gtm0002     172.16.32.23          Running   正常
GTM     gtm0001     172.16.32.34          Stopped   异常
CN      cn0001      172.16.32.34          Running   正常
DN      dn0001      172.16.32.34          Unknown   异常

检查结论
----------------------------------------------
1 条 ERROR，1 条 WARN，共 2 个异常点。

[1] ERROR R1  gtm0001
    地址: 172.16.32.34
    现象: 节点已停止，进程未运行
    建议: 用 opentenbase_ctl start -n gtm0001 拉起，并查看该节点 pg_log 最后 50 行确认停止原因

[2] WARN R1  dn0001
    地址: 172.16.32.34
    现象: 状态未知，拿不到节点信息（常见于主机不可达或 SSH 账号/端口不对）
    建议: 先 ssh 到该主机验证连通性与 opentenbase 账号，再重跑 status
```

两次都点出了预期的那一行，说明解析和规则都按预期工作。
另外三个边界也各跑过一次：

| 场景 | 命令 | 实际结果 |
| --- | --- | --- |
| 集中式样例不加开关 | `cluster_check.py samples/status_centralized.txt` | ERROR R3 "缺少 GTM 节点"，退出码 1 |
| 集中式样例加开关 | `... --centralized` | 通过，退出码 0 |
| 坏输入 | `cluster_check.py samples/status_malformed.txt` | stderr 提示"输入无法解析"，退出码 2 |
| JSON 输出 | `... --json \| python3 -c "import json,sys;json.load(sys.stdin)"` | JSON 合法，`verdict=fail`，2 条 findings |

## 6. 支持范围与已知边界

**支持**：`opentenbase_ctl status` 的纯文本输出，带不带 `-n` 过滤都行（`-n` 输出的地址会带端口，如
`172.16.32.23:11003`，正则里按整体字符串处理，不影响判断）；分布式与集中式两种形态；
状态值按字符串精确匹配（`Running` / `Stopped` / `Unknown`）。

**不支持 / 需要人工介入**：

1. **只认 v5.21.8 的这套文本格式**。工具换了输出格式（比如以后加 YAML/JSON 输出），正则要跟着改。
2. **不判断"假活"**。进程在跑但 SQL 打不通、复制延迟、GTM 脑裂，这些 status 文本里没有，工具看不出来；
   需要配合 `psql -c "select * from pgxc_node"`、`pg_stat_replication` 另行巡检。
3. **只看单份快照**，不做历史对比，因此无法发现"反复重启的节点"。
4. **`Unknown` 归为 WARN 而非 ERROR**：它既可能是主机宕机（严重），也可能只是 SSH 账号配错（不严重），
   在没有连通性探测的前提下不敢升级为 ERROR，留给人确认。
5. 节点名靠前缀（`gtm*`/`cn*`/`dn*`）识别角色；自定义命名规范需要在 `role_of()` 里加映射。
