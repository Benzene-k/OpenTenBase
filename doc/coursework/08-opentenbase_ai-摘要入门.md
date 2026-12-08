# opentenbase_ai 扩展实践 · 用 `ai.summarize()` 在库里做文本摘要

> 第 8 题。场景选**摘要**（分类见第 7 节，同一套机制换个函数）。
> 依据版本：本仓库 `master` 分支 commit `b2b129b`，扩展版本 `1.0`（`opentenbase_ai.control`）。
> **本文所有"预期结果"均为读源码推导，未在真实实例上执行**，见第 6 节。

## 1. 先给结论

`opentenbase_ai` 不是"在数据库里塞了个模型"，它做的是**把 HTTP 调用包成 SQL 函数**：

```
你的 SQL  ──►  ai.summarize(text)  ──►  拼一段 prompt
                                          │
                                          ▼
                              ai.generate_text() / ai.invoke_model()
                                          │
                                          ▼
                        查 ai_model_list 拿到 uri + 请求头 + 默认参数
                                          │
                                          ▼
                        http(...) 发 POST（pgsql-http 扩展干的活）
                                          │
                                          ▼
                     json_path 从响应 JSON 里抠出 choices[0].message.content
                                          │
                                          ▼
                                     返回 TEXT
```

所以它有三个必须同时成立的前提：**装好 http 扩展**、**在 `ai_model_list` 里登记一个模型**、
**数据库服务器能出网**。少一个都只会得到报错，不会得到摘要。

## 2. 资料出处

| 内容 | 位置 |
| --- | --- |
| `ai.summarize` 函数体（本题主角） | `contrib/opentenbase_ai/opentenbase_ai--1.0.sql` L467–478 — <https://github.com/OpenTenBase/OpenTenBase/blob/b2b129b35b58855ea0017650ab2abce192a4d93c/contrib/opentenbase_ai/opentenbase_ai--1.0.sql#L467-L478> |
| `ai.generate_text` → `ai.generate` 类型分派 | 同文件 L381–386、L274–379 |
| `ai.invoke_model`（发请求 + 校验状态码 + 抽 JSON） | 同文件 L63–125 |
| `ai.add_completion_model`（登记 OpenAI 兼容模型） | 同文件 L151–181 |
| `ai_model_list` 表结构（8 个字段） | 同文件 L9–18 |
| 扩展依赖声明 `requires = 'http'` | `contrib/opentenbase_ai/opentenbase_ai.control` L5 |
| GUC `ai.completion_model` 定义 | `contrib/opentenbase_ai/ai.c` L16–27 |
| 回归测试（只覆盖模型管理，**未覆盖 summarize**） | `contrib/opentenbase_ai/sql/opentenbase_ai.sql` + `expected/opentenbase_ai.out` |
| 依赖的 HTTP 扩展 | `contrib/pgsql-http/`（扩展名 `http`，`http_header` 类型定义见 `http--1.7.sql` L9） |

> 说明：仓库的 `doc/` 里目前**没有** `opentenbase_ai` 的使用文档（`grep -rn "opentenbase_ai" doc/` 无结果），
> 所以本题的说明只能从 SQL 定义、C 代码和回归测试反推。这一点本身也值得记下来。

## 3. `ai.summarize` 到底做了什么

源码只有 12 行，全文如下（去掉了 `$$` 包裹）：

```sql
CREATE OR REPLACE FUNCTION ai.summarize(
    text_content text,
    model_name text = NULL,          -- 不传就用 GUC ai.completion_model
    config jsonb = '{}'::jsonb       -- 覆盖 temperature / max_tokens 等
) RETURNS text AS $$
DECLARE
    prompt text;
BEGIN
    prompt := 'Summarize the following text concisely: ' || text_content;
    RETURN ai.generate_text(prompt, model_name, config);
END;
$$ LANGUAGE plpgsql;
```

三个要点：

1. **它没有"摘要算法"**，只是把固定英文前缀和你的文本拼起来。所谓"摘要能力"完全来自背后的模型。
2. **不传 `model_name` 时读会话 GUC `ai.completion_model`**，读不到就抛 `Completion model name is not set`。
3. **`config` 会和模型登记的 `default_args` 合并**（`ai.invoke_model` 里 `default_args || user_args`，
   JSONB 的 `||` 是按键覆盖），所以这里可以临时改 `temperature`、`max_tokens`，而不影响其他会话。

## 4. 前置条件

| # | 条件 | 怎么满足 | 缺了会怎样 |
| --- | --- | --- | --- |
| 1 | 编译安装两个扩展 | 在源码树 `make && make install`（`contrib/pgsql-http` 与 `contrib/opentenbase_ai`；后者 Makefile 的 `EXTRA_INSTALL` 已声明依赖前者） | `CREATE EXTENSION` 报 "could not open extension control file" |
| 2 | `http` 扩展 | `CREATE EXTENSION http;` | 建 `opentenbase_ai` 时报依赖缺失（`requires = 'http'`） |
| 3 | 一个 OpenAI 兼容的 endpoint | 云端 API，或本地 vLLM / Ollama 的兼容网关 | 请求 404/连接超时 |
| 4 | 凭据（token） | 调 `ai.add_completion_model(..., token)` 写入 `Authorization: Bearer ...` | 401，`ai.invoke_model` 抛 `Failure in http-request. http_code: 401` |
| 5 | CN 所在主机能出网 | 代理 / 放行出口 | 连接超时或 DNS 失败 |
| 6 | 建扩展的权限 | 一般用超级用户，或 `CREATE` 权限 + 对 `public.ai_model_list` 的写权限 | 权限拒绝 |

> 第 5 条最容易被忽略：`http()` 是在**数据库服务端进程**里发请求的，不是你 psql 那台机器的网络。
> 你在本机 `curl` 通，不代表 CN 能通。

## 5. 调用方式（四步）

### 第 1 步：建扩展

```sql
CREATE EXTENSION IF NOT EXISTS http;
CREATE EXTENSION IF NOT EXISTS opentenbase_ai;
```

预期结果（推导）：

```
CREATE EXTENSION
CREATE EXTENSION
```

### 第 2 步：登记一个 OpenAI 兼容的对话模型

```sql
SELECT ai.add_completion_model(
    'mini',                                                   -- 你在 SQL 里用的别名
    'https://api.openai.com/v1/chat/completions',              -- uri
    '{"model":"gpt-4o-mini","temperature":0.2,"max_tokens":256}'::jsonb,  -- default_args
    'sk-****',                                                 -- token（真实值别提交到仓库）
    'openai'                                                   -- provider，仅作标记
);
```

预期结果（推导）：函数返回 `t`（`INSERT` 成功）；`json_path` 被自动写成
`SELECT %L::jsonb->'choices'->0->'message'->>'content'`，这就是"从响应里取哪一段"。

核对一下登记结果：

```sql
SELECT model_name, model_provider, uri, default_args FROM ai.models;
```

预期结果（推导）：

```
 model_name | model_provider |                  uri                   |                        default_args
------------+----------------+----------------------------------------+-----------------------------------------------------------
 mini       | openai         | https://api.openai.com/v1/chat/completions | {"model": "gpt-4o-mini", "max_tokens": 256, "temperature": 0.2}
(1 row)
```

> `jsonb` 输出时键会按长度/字典序重排，实际顺序可能与上面不同，这是正常的。

### 第 3 步：指定默认模型（会话级）

```sql
SET ai.completion_model = 'mini';
```

预期结果（推导）：`SET`。这是 `PGC_USERSET` 级别的 GUC（`ai.c` L16），只影响当前会话；
换一个连接要重新 `SET`，或者写进 `postgresql.conf` 做成全局默认。

### 第 4 步：摘要

```sql
SELECT ai.summarize(
  'OpenTenBase 是一个企业级分布式数据库管理系统，基于 Postgres-XL 发展而来。'
  '它支持 SQL 标准的一个扩展子集，包括事务、外键、用户自定义类型和函数，'
  '并增加了并行计算、安全、管理、审计等能力。集群由多个协调节点（CN）、'
  '数据节点（DN）和全局事务管理节点（GTM）组成；用户数据存放在 DN 上，'
  'CN 只保存元数据，GTM 负责全局事务管理。'
);
```

预期结果（推导）：

```
                     summarize
--------------------------------------------------
 OpenTenBase 是分布式数据库，数据存于 DN，CN 管元数据，GTM 管全局事务。
(1 row)
```

**具体文字取决于模型和 `temperature`，不可精确预设**；可预设的只有"返回 1 行 1 列、类型为 `text`、
内容是比原文短的自然语言句子"。

### 第 5 步（可选）：直接对表批量摘要

```sql
ALTER TABLE articles ADD COLUMN summary text;   -- 先加列，避免每行都打一次 API
UPDATE articles SET summary = ai.summarize(body) WHERE summary IS NULL;
```

预期结果（推导）：每行触发一次 HTTP 请求；`UPDATE n`。
**这一条务必先看第 7 节的成本提醒再动手。**

## 6. 尚未执行的步骤（如实标注）

| 项 | 状态 | 说明 |
| --- | --- | --- |
| 编译 `contrib/pgsql-http`、`contrib/opentenbase_ai` | **未执行** | 本机为 Windows 源码树，无 OpenTenBase 实例与编译产物 |
| `CREATE EXTENSION http / opentenbase_ai` | **未执行** | 同上 |
| 任何真实的模型 API 调用 | **未执行** | 无 token、无可用端点，且不应把课程凭据写进仓库 |
| 第 5 节所有 SQL 的输出 | **推导** | 依据 SQL 函数体与 `RAISE` 分支推导；格式参照 `expected/opentenbase_ai.out` 中同类 `SELECT` 的输出样式 |
| 回归测试 `make check`（REGRESS = opentenbase_ai） | **未执行** | 该测试依赖 `https://httpbin.org/post`，需要出网；且只测模型增删改查，不测摘要 |

## 7. 支持范围与已知边界

**支持**：任何 OpenAI 兼容的 `/chat/completions` 与 `/embeddings`（`add_completion_model` /
`add_embedding_model`）；任意自定义 HTTP 接口（用底层的 `ai.add_model` 手写 `json_path`）；
同一会话内切换模型（重新 `SET` 或给函数传第二个参数）。

**不支持 / 需要自己补的坑**：

1. **长文本不切块**。`ai.summarize` 把整段文本原样塞进一个 prompt，超出模型上下文会直接被服务端拒绝
   （返回非 200 → 抛异常）。要做长文摘要，得自己在 SQL 里分块、逐块摘要、再摘要摘要。
2. **无重试、无超时控制**。失败一次就报错回滚，批量 `UPDATE` 中途失败会留下部分已写入的行（需自己包事务/断点续跑）。
3. **无并发上限**。`UPDATE ... SET summary = ai.summarize(body)` 会逐行串行调用，大表上非常慢，且可能触发服务端限流（429）。
4. **结果不落缓存**。同一段文本摘要两次会调用两次 API，重复付费。
5. **数据出库**。文本会明文发到第三方 API，涉及个人信息/合同条款时须先脱敏——这一点在数据库内部做比在应用层更容易被忽略。
6. **`json_path` 是 `format()` 拼进去的 SQL 片段**（`EXECUTE format(json_path_v, response_content)`），
   只应来自可信配置；`add_model` 需要写 `ai_model_list` 的权限，别把这个权限开给普通业务账号。

### 想改成"分类"场景？

同一套机制，换函数即可，不需要新建模型：

| 需求 | 现成函数 | 返回 | prompt 约定 |
| --- | --- | --- | --- |
| 情感/倾向四分类 | `ai.sentiment(text)`（L438） | `text` | 只允许 `positive / negative / neutral / mixed` 四个词 |
| 是/否二分类 | `ai.generate_bool(prompt)`（L410） | `boolean` | 只允许 `true / false`，代码里还会把 `yes/1/t` 归一成 `true` |
| 打分（0-10） | `ai.generate_int(prompt)`（L388） | `integer` | 只允许一个整数，返回前会用正则剔除非数字字符 |

分类比摘要更"可控"：返回值的取值域是封闭的，可以直接拿来做 `CHECK` 约束或 `GROUP BY` 统计。
但也更依赖 prompt 的约束力——`ai.sentiment` 的 prompt 只写了"respond with only one word"，
模型偶尔仍会返回一句话，落库前建议加约束或 `CASE` 兜底。

## 8. 如果要在课堂现场演示（建议路线）

1. 讲 30 秒原理（第 1 节那张流程），强调"HTTP 调用被包成 SQL 函数"。
2. 现场只跑 `CREATE EXTENSION` + `ai.add_model` 到一个**本地 mock**（如 httpbin 或自建 echo 服务），
   展示 `ai_model_list` 里登记了什么、`invoke_model` 拼出的 SQL 是什么（`RAISE DEBUG` 能看到）。
3. 摘要本身用提前录好的返回截图，避免现场网络/额度问题。
4. 收尾抛问题：**"如果模型返回 429，`UPDATE` 到第 500 行失败，已写入的 499 行怎么办？"**
   ——这正好引出第 7 节第 2、3 条边界。
