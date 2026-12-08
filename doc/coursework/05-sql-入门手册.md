# SQL 入门手册 · 读懂一条 OpenTenBase 建表语句

> 第 5 题。选的是项目文档里真实存在的一条示例：**带分布键的 `CREATE TABLE`**。
> 原示例出处：`doc/src/sgml/ddl.sgml` 第 170–174 行（commit `b2b129b`）
> 链接：<https://github.com/OpenTenBase/OpenTenBase/blob/b2b129b35b58855ea0017650ab2abce192a4d93c/doc/src/sgml/ddl.sgml#L170-L174>

## 1. 原示例长什么样

```sql
CREATE TABLE products (
    product_no integer,
    name text,
    price numeric
) DISTRIBUTE BY HASH(product_no);
```

它出现在文档 "Creating a Table"（建表）一章里，讲完"表可以分布到多个 Datanode 上"之后，
用这三列的商品表作例子，说明**用什么列做分布键、行会落到哪个节点**。

## 2. 它有什么用

一句话：**它建的不是一张普通的表，而是一张"按 `product_no` 的哈希值切开放到各个 DN 上"的分布式表。**

- 普通 PostgreSQL 的 `CREATE TABLE` 只决定"有哪些列"；
- 这条语句在列定义之后多了 `DISTRIBUTE BY HASH(product_no)`，额外决定了"**每一行数据物理上住在哪个 DN**"；
- 好处是：按 `product_no` 做等值查询或 JOIN 时，CN 能直接算出目标行在哪个 DN，
  只把请求发给那一个 DN，而不是广播给所有 DN（文档原话：*"the Coordinator may be able to determine the
  exact location of target row from incoming statement"*）。

所以这条语句是理解 OpenTenBase"分布式"和普通单机数据库差别的最小入口：
表结构没变，**数据的位置成了 schema 的一部分**。

## 3. 推荐的阅读顺序

初学者最容易犯的错是从 SQL 的第一个字符开始逐字读，读完不知道为什么要有最后那一行。
按下面这个顺序读，四步大约 10 分钟：

| 步骤 | 读什么 | 读到什么程度 | 位置 |
| --- | --- | --- | --- |
| ① 先读"人话" | 示例前后的说明段落 | 知道 `DISTRIBUTE BY` 在解决什么问题，先不看语法 | `ddl.sgml` 第 148–169 行 |
| ② 再读 SQL | 示例本身 | 能指出哪部分是"普通建表"、哪部分是"OpenTenBase 加的" | `ddl.sgml` 第 170–174 行 |
| ③ 看它跑起来 | `start.sgml` 里的同类实操：建表 → `\d+` → 插 100 行 → 按 `xc_node_id` 分组计数 | 知道怎么用一条 SQL 验证"数据真的分开了" | `start.sgml` 第 364–430 行 |
| ④ 查全集 | `DISTRIBUTE BY` 的完整语法（`HASH` / `MODULO` / `ROUNDROBIN` / `REPLICATION`） | 知道这条语句还有哪些兄弟写法 | `ref/create_table_as.sgml`、`ref/alter_table.sgml` |

第 ③ 步为什么重要：**光看建表语句看不出数据分没分开**，必须靠 `xc_node_id` 这个系统列
（它记录每行来自哪个 DN）分组计数才能验证。这也是文档自己的验证方式，不是我们发明的。

## 4. 逐部分拆开看

```sql
CREATE TABLE products (        -- ①
    product_no integer,        -- ②
    name text,                 -- ②
    price numeric              -- ②
) DISTRIBUTE BY HASH(product_no);   -- ③
```

### ① `CREATE TABLE products (`

在**当前连接的 CN 上**建一张名为 `products` 的表。这一半和 PostgreSQL 完全一样。

要注意的是"在 CN 上建"这句话的真实含义：CN 只存元数据（表定义、分布信息），
**行数据一行都不在 CN 上**。CN 更像一个"知道数据在哪儿的调度台"。

### ② 三个列定义 `product_no integer, name text, price numeric`

普通的列名 + 类型。三条语法细节值得记住：

- 列之间用**逗号**分隔，最后一列后面**不能有逗号**（初学者最高频的报错）；
- `numeric` 是不带精度的任意精度小数，放价格是对的（别用 `float`，会丢精度）；
- 这里的 `product_no` 后面会被复用两次（一次作列、一次作分布键），所以名字要写准。

### ③ `) DISTRIBUTE BY HASH(product_no);`

这是 OpenTenBase 相对 PostgreSQL 的扩展，逐词拆：

| 片段 | 含义 |
| --- | --- |
| `)` | 列定义结束，**注意分号在最后**，不是在这里 |
| `DISTRIBUTE BY` | "按……分布"，声明这张表怎么摊到各个 DN 上 |
| `HASH` | 分布算法：对分布键的值做哈希，再按 DN 数量取模决定落点 |
| `(product_no)` | 分布键（distribution column），必须是 ① 里定义过的列 |
| `;` | 语句结束符。psql 里只有遇到分号才会把语句发出去执行 |

**四种分布方式的区别**（同一条语句换个词就行）：

| 写法 | 行的落点 | 适用场景 |
| --- | --- | --- |
| `DISTRIBUTE BY HASH(col)` | 按 `col` 哈希，值相同的行必在同一 DN | 大表、按该列频繁等值查询/JOIN |
| `DISTRIBUTE BY MODULO(col)` | 按 `col` 取模 | 分布键是连续整数、想均匀切开 |
| `DISTRIBUTE BY ROUNDROBIN` | 按插入顺序轮流发 | 没有合适分布键、只求均匀 |
| `DISTRIBUTE BY REPLICATION` | 每个 DN 存一份全量副本 | 小维表，随时要 JOIN、不想跨节点搬数据 |

### 选分布键的三条经验（文档没明说，但踩坑最多）

1. **选高基数、且查询里常出现在 `WHERE`/`JOIN` 条件里的列**。`product_no` 符合；`price` 不符合 ——
   价格重复度高、还会变，按价格分会导致数据倾斜。
2. **别选会被频繁更新的列**。改分布键的值 = 这行要从一个 DN 搬到另一个 DN，代价很高。
3. **大表和小表 JOIN 时，让两张大表按 JOIN 键同分布**，才能避免跨节点搬数据。

## 5. 预期结果

> 以下输出**是按文档语义推导的预期结果**，本次并未在真实集群上执行
> （本机只有源码，没有部署 CN/DN/GTM，见第 7 节"尚未执行的步骤"）。
> 格式参照文档 `start.sgml` 中结构相同的 `disttab` 实测输出。

### 5.1 建表语句本身

```
CREATE TABLE
```

psql 成功执行 DDL 后只回一个标签，不返回行。

### 5.2 用 `\d+` 确认分布信息（关键一步）

```
testdb=# \d+ products
                          Table "public.products"
   Column   |  Type   | Modifiers | Storage  | Stats target | Description
------------+---------+-----------+----------+--------------+-------------
 product_no | integer |           | plain    |              |
 name       | text    |           | extended |              |
 price      | numeric |           | main     |              |
Has OIDs: no
Distribute By: HASH(product_no)
Location Nodes: ALL DATANODES
```

**要看的就是最后两行**：`Distribute By: HASH(product_no)` 证明分布键生效了；
如果写错成 `Distribute By: REPLICATION` 或 `Location Nodes` 不对，说明语句被解析成了别的意思。

### 5.3 插数据后验证"真的分开了"

```
testdb=# INSERT INTO products
testdb-#   SELECT g, 'goods_' || g, (g % 50)::numeric
testdb-#   FROM generate_series(1, 100) AS g;
INSERT 0 100

testdb=# SELECT xc_node_id, count(*) FROM products GROUP BY xc_node_id;
 xc_node_id | count
------------+-------
 -560021589 |    42
  352366662 |    58
(2 rows)
```

预期要点：

- 返回**两行**（说明数据落在 2 个 DN 上，而不是挤在 1 个）；
- 两个 `count` 之和 = 100；
- 两行数字**不必相等**（文档明确说了 *"the distribution can be slightly uneven because of the HASH function"*），
  42/58 这种偏差是正常的；但如果出现 95/5，就该怀疑分布键选得不好。

`xc_node_id` 的取值是节点 id，跟 `pgxc_node` 里的 `node_id` 对得上（文档 `start.sgml` 有对照示例）。

### 5.4 查询计划层面（进阶，可选）

```
testdb=# EXPLAIN SELECT * FROM products WHERE product_no = 42;
```

预期能在计划里看到只向**一个** DN 下发的 `Remote Subquery Scan`（而不是 `Remote Subquery Scan on all`）。
这正是 `HASH` 分布相对 `ROUNDROBIN` 的价值所在。这一条属于推导，不同版本计划输出措辞可能不同。

## 6. 同学试读任务

> 请一位同学按上面的四步读一遍，然后回答这三个问题（答案在文末，先别翻）：

1. 这条语句里，**哪一部分是 PostgreSQL 原本就有的，哪一部分是 OpenTenBase 才有的**？
2. 如果把 `HASH(product_no)` 换成 `REPLICATION`，`\d+` 的最后两行会变成什么？适合放什么表？
3. `price` 也是列，为什么文档选 `product_no` 而不是 `price` 当分布键？举一个选了 `price` 会出问题的查询。

读完之后请用一句话复述：**"建分布式表 = 建表 + 声明数据怎么分。"**
如果这句话说不出来，说明第 ①② 步没读透，回去补。

## 7. 尚未执行的步骤（如实标注）

| 项 | 状态 | 原因 |
| --- | --- | --- |
| 在真实集群执行 `CREATE TABLE` / `INSERT` | **未执行** | 本机只有源码树，未编译安装，也无 CN/DN/GTM 进程 |
| `\d+` 与 `xc_node_id` 的实际输出 | **推导** | 按 `start.sgml` 中 `disttab` 的同构实测输出推导 |
| `EXPLAIN` 的计划文本 | **推导** | 版本相关，措辞可能与实际不同 |

## 附：试读任务参考答案

<details>
<summary>点开看答案</summary>

1. `CREATE TABLE ... ( 列定义 )` 是 PostgreSQL 原生语法；`) DISTRIBUTE BY HASH(product_no)` 是 OpenTenBase
   （源自 Postgres-XL）的扩展子句，PostgreSQL 原生不认。
2. 会变成 `Distribute By: REPLICATION`，且 `Location Nodes: ALL DATANODES` 不变 —— 但含义完全不同：
   每个 DN 都存一份**全量**数据。适合小维表（如省份、商品类目），写入会放大到所有 DN，不适合大事实表。
3. 因为 `price` 重复度高、分布容易倾斜，而且会随业务更新（改价 = 搬行），且很少作为等值查询条件。
   会出问题的查询：`SELECT * FROM products WHERE price > 100;` —— 范围查询用不上分布键，
   CN 只能把请求广播到**所有** DN，`HASH` 的好处全丢了。

</details>

---
**资料出处**

- 原示例：`doc/src/sgml/ddl.sgml` L170–174 — <https://github.com/OpenTenBase/OpenTenBase/blob/b2b129b35b58855ea0017650ab2abce192a4d93c/doc/src/sgml/ddl.sgml#L170-L174>
- 分布方式说明（HASH / MODULO / ROUNDROBIN / REPLICATION）：同文件 L148–205
- 实操验证（`\d+`、`xc_node_id`）：`doc/src/sgml/start.sgml` L364–430 — <https://github.com/OpenTenBase/OpenTenBase/blob/b2b129b35b58855ea0017650ab2abce192a4d93c/doc/src/sgml/start.sgml#L364-L430>
- 语法全集：`doc/src/sgml/ref/create_table_as.sgml` L30、`doc/src/sgml/ref/alter_table.sgml` L768
