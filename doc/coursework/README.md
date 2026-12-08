# OpenTenBase 课堂作业 · 第 5–8 题交付包

对应源码：`E:\TXtest\OpenTenBase`（远程 `github.com/OpenTenBase/OpenTenBase`，分支 `master`，
commit `b2b129b35b58855ea0017650ab2abce192a4d93c`，2026-11-09）。
下文所有 GitHub 链接都钉在这个 commit 上，避免日后 master 变了链接失效。

## 文件清单

| 题目 | 交付物 | 形态 |
| --- | --- | --- |
| 5. SQL 入门手册 | [`05-sql-入门手册.md`](05-sql-入门手册.md) | Markdown，含原示例链接、阅读顺序、逐部分拆解、预期结果、同学试读任务 |
| 6. 数据库图解卡片 | [`06-数据库图解卡片.html`](06-数据库图解卡片.html) | 独立 HTML（内嵌 SVG），双击即可看/投屏/打印 |
| 7. 数据库小工具 | [`07-cluster-check/`](07-cluster-check/) | 可运行 Python CLI + 4 份固定样例 + 运行说明与核对记录 |
| 8. opentenbase_ai 实践 | [`08-opentenbase_ai-摘要入门.md`](08-opentenbase_ai-摘要入门.md) | Markdown，含前置条件、调用步骤、预期结果、出处、未执行项 |

## 各项做到哪一步

### 第 5 题 · SQL 入门手册
选了文档里真实存在的一条 `CREATE TABLE ... DISTRIBUTE BY HASH(product_no)`
（`doc/src/sgml/ddl.sgml` L170–174）。手册顺着"先读人话 → 再读 SQL → 看它跑起来 → 查语法全集"
四步讲，重点解释 `DISTRIBUTE BY` 这一行到底改变了什么，并给出按文档语义推导的
`\d+`、`xc_node_id` 分组计数输出（明确标注为**预期结果**，未实机执行）。
末尾附三个试读问题和折叠答案，可直接发给同学做。

### 第 6 题 · 图解卡片
画的是 CN / DN / GTM 三角色（不是事务、JOIN），一张图讲完"一条查询怎么被分出去"：
客户端 → CN → 两个 DN，GTM 在下方向 CN 与 DN 发事务号。
配了白话版一句话、三个角色各自的"管什么/不管什么/挂了怎样"、三个常见误解、
四条项目资料链接，最后一节是给另一组的复述题 + 评判标准 + 参考复述。

### 第 7 题 · 小工具（**唯一实际跑通的**）
选了"集群巡检 CLI"子题：解析固定版本 `opentenbase_ctl status` 的样例文本，指出异常节点。
输入/处理/输出三段齐全：

- 输入：4 份样例（正常、1 停 1 未知、集中式无 GTM、彻底不是 status 输出）
- 处理：R1 节点状态 / R2 汇总一致性 / R3 角色完整性 / R4 重复标识，四条规则
- 输出：中文报告（或 `--json`）+ 退出码 0/1/2

已在本机（Python 3.13.14）实跑：正常样例退出码 0、异常样例退出码 1 且准确点出
`gtm0001` Stopped 与 `dn0001` Unknown、坏输入退出码 2。逐条输出见该目录 `README.md` 第 5 节。

### 第 8 题 · opentenbase_ai
场景选**摘要**（`ai.summarize`）。写清了它是"HTTP 调用被包成 SQL 函数"而非库内推理，
列了 6 条前置条件（含"出网的是数据库服务器，不是你本机"这个易错点）、
四步调用 SQL 及各自的预期输出、源码里 4 条 `RAISE` 异常路径、
以及 6 条边界（长文不切块、无重试、无并发上限、不缓存、数据出库、`json_path` 是拼出来的 SQL）。
所有未执行项单列一节标注。

## 关于"执行"与"推导"的边界

| 内容 | 状态 |
| --- | --- |
| 第 7 题工具的正常/异常/坏输入运行结果 | **真实执行**，输出原样贴出 |
| 第 5 题 `\d+`、`xc_node_id`、`EXPLAIN` 输出 | **推导**，依据 `start.sgml` 同构实测样例 |
| 第 8 题所有 SQL 调用与返回 | **推导**，依据函数体与 `RAISE` 分支 |
| 建集群、编译安装、真实 API 调用 | **未执行**（无实例、无凭据） |

## 复现第 7 题（30 秒）

```bash
cd 07-cluster-check
python3 cluster_check.py samples/status_normal.txt      # 期望退出码 0
python3 cluster_check.py samples/status_abnormal.txt    # 期望退出码 1，报 gtm0001 / dn0001
```
