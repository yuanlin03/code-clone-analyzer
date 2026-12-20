# 基于语法结构与静态数据流分析的 Java 代码克隆检测工具

*Java Code Clone Detection Based on Syntactic Structure and Static Data-Flow Analysis*

## 摘要

传统代码克隆检测利用词法序列和语法结构刻画代码相似性，但难以直接反映变量定义与使用之间的依赖关系。本项目实现了一个面向 Java 源码的克隆检测工具，在 Token、AST-like 频率特征及局部连续匹配的基础上，构建带词法绑定的中间表示（IR）和控制流图（CFG），通过通用 Worklist 求解器实现 Reaching Definitions、Liveness Analysis 和 Constant Propagation，并将分析结果转化为独立的相似度证据。系统支持方法匹配、文件级证据聚合、批量比较、命令行及 Streamlit 界面。

在预先构造的 100 对 Java 程序上，独立语句重排的 Def-Use 平均相似度为 1，而数据依赖修改组为 0.7497；活跃性增强特征将纯计算死值插入组的平均相似度从 0.8797 提升至 1，并保留全部十个潜在异常计算；常量感知表达式使十对常量改写的平均相似度从 0 提升至 1。增强方法匹配将目标对应关系召回率从 65/99 提升至 75/99。实验也揭示了 CFG 特征的局限、频率特征碰撞和静态分析开销。本工具针对有限的过程内标量 Java 子集，不提供一般语义等价证明或抄袭判定。

**关键词：** 代码克隆检测；静态程序分析；控制流图；数据流分析；定义使用链；常量传播

## 目录

1. [问题定义与贡献](#1-问题定义与贡献)
2. [系统架构与基础检测](#2-系统架构与基础检测)
3. [程序表示与控制流](#3-程序表示与控制流)
4. [通用数据流求解器](#4-通用数据流求解器)
5. [静态分析算法](#5-静态分析算法)
6. [增强特征与方法匹配](#6-增强特征与方法匹配)
7. [系统实现与使用](#7-系统实现与使用)
8. [实验设计与结果](#8-实验设计与结果)
9. [验证与局限性](#9-验证与局限性)
10. [结论](#10-结论)

## 1. 问题定义与贡献

代码克隆通常包括仅格式或注释变化的 Type-1、标识符或字面量变化的 Type-2、存在语句增删改的 Type-3，以及语法差异较大但行为相似的 Type-4。本文使用这些类型解释检测动机，而非为所有实验样本赋予通用克隆标签。工具主要覆盖 Type-1/2 和部分 Type-3 变换，不声称解决一般 Type-4 检测。

例如，两个方法可能拥有几乎相同的 Token 序列和 AST 节点计数，但某个表达式读取了不同变量，导致返回值变化。反过来，独立声明的重排可能改变序列相似度，却不改变数据依赖。由此产生三个问题：如何获取数据依赖证据？如何减少无关计算和常量写法对特征的干扰？如何在词法匹配遗漏时保守地恢复方法对应关系？

本项目的贡献是：（1）实现从 Java CST 到带作用域绑定的标量 IR 和正常控制流 CFG；（2）复用通用不动点求解框架实现三种经典数据流分析；（3）将数据流事实转化为可解释的独立特征，并实现保守的增强方法匹配；（4）提供可运行工具、测试及可复现实验。这里的贡献是课程项目中的工程设计与算法应用，并非声称提出新的通用数据流理论。

## 2. 系统架构与基础检测

```mermaid
flowchart TD
    S[Java source] --> P[Tree-sitter CST]
    P --> T[Tokens and normalization]
    P --> A[AST-like counters]
    P --> I[Method IR and binding]
    I --> G[CFG]
    G --> R[Reaching definitions]
    G --> L[Liveness]
    G --> C[Constant propagation]
    R --> D[Def-use chains]
    D --> F[Static feature extraction]
    L --> F
    C --> F
    G --> F
    T --> B[Lexical and local comparison]
    A --> B
    T --> M[Method matching]
    F --> M
    M --> E[Independent file evidence]
    B --> U[CLI and Web UI]
    E --> U
```

### 2.1 词法表示与归一化

[parser.py](src/codeclone/parser.py) 使用 Tree-sitter Java 解析 UTF-8 源码，遇到 ERROR 或缺失节点时报告语法错误；这不等于 Java 编译或类型检查。[tokenizer.py](src/codeclone/tokenizer.py) 按源码顺序提取有效 Token，忽略注释，保留半开字节区间及行列位置。[normalization.py](src/codeclone/normalization.py) 提供 RAW（保留名称）、GENERIC（统一标识符类别）、CONSISTENT（按首次出现顺序一致编号）。CONSISTENT 是词法归一化，不等同于作用域绑定；可选字面量归一化与标识符策略独立。

### 2.2 全局序列与频率相似度

设两个 Token 序列长度为 $m,n$，最长公共子序列长度为 $L$：

$$S_{LCS}=\frac{2L}{m+n}.$$

LCS 保留相对顺序而不要求连续。实现使用滚动行动态规划，时间复杂度 $O(mn)$，辅助空间 $O(\min(m,n))$。N-gram 则提取重叠的连续 n 元组计数，以余弦相似度比较频率向量：

$$S_{cos}(x,y)=\frac{x\cdot y}{\|x\|_2\|y\|_2}.$$

两个空序列的 LCS 为 1，仅一侧为空为 0；双方不足 n 个 Token 时，N-gram 使用序列是否完全相同作为回退。实现见 [similarity.py](src/codeclone/similarity.py)。

### 2.3 AST-like 与局部克隆

[ast_analyzer.py](src/codeclone/ast_analyzer.py) 从 CST 投影语法节点及直接保留边 `(parent, field_role, child)`，忽略注释、普通标点和标识符拼写，保留有意义的运算符与字面量类别。分别计算节点、边计数向量的余弦相似度。这不是树编辑距离，也不是编译器语义 AST。

[clone_detector.py](src/codeclone/clone_detector.py) 使用最长公共子串动态规划寻找达到最小长度的极大连续 Token 匹配，而不是用 LCS 直接定位源码。每侧覆盖率为所有匹配区间并集长度除以该侧 Token 数；空侧覆盖率为 0。并集避免重复片段造成覆盖率超过 100%。原始字节跨度用于恢复源码片段，包括匹配区域内部的空白和注释。动态规划时间为 $O(mn)$，滚动行空间为 $O(\min(m,n))$，另计输出及排序成本。

## 3. 程序表示与控制流

### 3.1 IR 与变量绑定

[ir.py](src/codeclone/ir.py) 和 [binding.py](src/codeclone/binding.py) 将普通方法提取为不可变的表达式、语句和读写效果。MethodId 区分方法，VariableId 区分方法内变量；作用域栈负责解析名称引用，同名兄弟块局部变量不会被混为同一变量。复合赋值和自增减先读后写，未初始化声明不产生初始化写入。源码位置使用 UTF-8 半开字节区间。

支持 int/boolean 参数和局部变量、选定标量运算、声明、赋值、更新、if/else、while、基本 for、return、无标签 break/continue。字段、数组、调用、对象分配及其他不支持构造会使相应方法的完整标量分析不可用，而非被当成无效果语句。其他方法仍可独立分析。

### 3.2 CFG

[cfg.py](src/codeclone/cfg.py) 构建 Entry、Exit、语句及条件节点和带标签的边，维护前驱、后继及从 Entry 可达的节点集合。普通非空块不额外制造连接节点；return 直接连向 Exit；while 的 continue 回到条件；for 的 continue 先进入 update 再回条件；break 进入循环之后的控制流。条件中的受支持短路逻辑拆分为按求值顺序执行的条件节点。

下面是教学示例（不是正式实验样本）：

```java
int f(int a) {
    int x = 1;
    if (a > 0) x = 2;
    return x;
}
```

```mermaid
flowchart TD
    E[Entry] --> D[x = 1]
    D --> Q{a > 0}
    Q -->|true| W[x = 2]
    Q -->|false| R[return x]
    W --> R
    R --> X[Exit]
```

该图描述正常控制流，不包含 Java 异常边，也不根据常量分析删除分支。CFG 的作用是为后续数据流方程提供控制流传播关系，而不只是计算图形相似度。

## 4. 通用数据流求解器

### 4.1 抽象域与数据流方程

具体程序可能拥有大量执行路径与状态。数据流分析以抽象事实表示关心的性质，并在控制流合流处使用 join 合并事实。抽象域提供 bottom、join、相等判定及可选偏序检查；分析问题提供方向、边界事实和传递函数。实现见 [dataflow.py](src/codeclone/dataflow.py)。

前向分析：

$$IN[n]=\bigsqcup_{p\in pred(n)}OUT[p],\qquad OUT[n]=T_n(IN[n]).$$

后向分析：

$$OUT[n]=\bigsqcup_{s\in succ(n)}IN[s],\qquad IN[n]=T_n(OUT[n]).$$

Entry 或 Exit 使用对应边界条件。不可达节点的事实标记为不可用，不参与可达节点的 join。

### 4.2 Worklist 与收敛

```text
initialize reachable IN and OUT to bottom
queue = all reachable nodes in deterministic ID order
while queue is not empty:
    n = pop(queue)
    if forward:
        IN[n] = boundary or join(reachable predecessor OUT)
        new = transfer(n, IN[n])
        if new != OUT[n]:
            OUT[n] = new
            enqueue reachable successors not already queued
    else:
        OUT[n] = boundary or join(reachable successor IN)
        new = transfer(n, OUT[n])
        if new != IN[n]:
            IN[n] = new
            enqueue reachable predecessors not already queued
return converged facts
```

以上是核心逻辑伪代码，实际实现还检查事实及资源限制。对有限高度格、单调传递函数，从 bottom 迭代可达到最小不动点；这是使用该求解框架的理论条件，而非求解器自动证明任意调用者满足这些条件。三个内置分析采用有限域，不需要 widening。默认工作队列处理上限为 100,000 次；超限报告错误，不将部分结果标为收敛。运行成本取决于节点处理次数及 join/transfer 成本，不能为任意抽象域宣称统一线性复杂度。

## 5. 静态分析算法

### 5.1 Reaching Definitions

定义全集 $D$ 由静态写入位置及参数定义构成，抽象域为 $(\mathcal P(D),\subseteq)$，bottom 为 $\varnothing$，join 为集合并。参数定义在入口建立。对节点 n：

$$OUT[n]=GEN[n]\cup(IN[n]\setminus KILL[n]).$$

GEN 包含该节点产生的定义，KILL 删除被同一 VariableId 的写入覆盖的定义。未初始化声明只清除旧定义，不产生新定义。循环中重复执行同一写入仍对应同一个静态定义位置。

在第 3 节示例中，令 $d_1$ 为 `x=1`，$d_2$ 为 `x=2`。条件为真时 $d_2$ 杀死 $d_1$，为假时 $d_1$ 保留；return 的 IN 包含二者。这是 may-analysis：某定义可能到达，并不证明每条路径都已初始化。实现见 [reaching_definitions.py](src/codeclone/reaching_definitions.py)。

### 5.2 Def-Use Chains

[def_use.py](src/codeclone/def_use.py) 为每个读出现位置建立 UseId，并从该节点的 IN 中选择同一 VariableId 的到达定义，建立定义到使用的边。边保留读的上下文、运算符路径、操作数位置和源码跨度。上述示例中，$d_1,d_2$ 均连接到 `return x` 的读。复合赋值的读发生在当前写入之前，循环还可能形成同一静态节点上的循环携带依赖。

Def-Use 是本项目连接程序分析与克隆检测的核心：语句顺序变化不必然改变定义使用关系，而读取来源或操作数位置变化可能改变依赖特征。它不是完整的程序依赖图（PDG），不包含一般控制依赖、堆别名或过程间依赖。

### 5.3 Liveness Analysis

活跃性关注某变量当前值是否可能在下一次覆盖之前被使用。设变量全集为 V，域为 $(\mathcal P(V),\subseteq)$，bottom 为空，join 为并，Exit 的 OUT 为空。

$$OUT[n]=\bigcup_{s\in succ(n)}IN[s]$$

$$IN[n]=USE[n]\cup(OUT[n]\setminus DEF[n]).$$

USE 是节点内首次写入前的读，DEF 包括写入和未初始化声明造成的失效。实现从 OUT 逆序重放节点内效果，判断每个写入值是否活跃，而非仅按变量名称判断。见 [liveness.py](src/codeclone/liveness.py)。

以实际 C04-P01 为例，B 在 `int x=a+1; return x+b;` 之间插入 `int unused=a+b;`。在该写入之后，后续 return 需要 x、b，但不需要 unused，因此 unused 的写入是死值候选。是否可以忽略其计算证据仍需要额外的安全性判断（第 6 节）。

### 5.4 Constant Propagation

[constant_propagation.py](src/codeclone/constant_propagation.py) 使用固定变量全集上的不可变环境。整个环境有独立的不可达 bottom；可达环境中每个变量具有类型化常量、Uninitialized 或 Unknown。对同一类型，具体常量与 Uninitialized 是互不可比的原子，Unknown 是上界。相同值 join 后保持，不同值 join 后成为类型化 Unknown；不可达环境是 join 单位元。

```mermaid
flowchart BT
    A[Constant 1] --> U[Typed Unknown]
    B[Constant 2] --> U
    C[Uninitialized] --> U
```

此图只展示单变量的部分偏序；环境级 bottom 不等于变量未初始化。入口参数为 Unknown，局部变量为 Uninitialized。传递函数对声明、赋值、复合赋值、更新计算抽象值并更新环境。分支合流使用逐变量 join，不做分支条件精化。

例如 `int k=4; return a+k;` 中 k 的到达值为常量 4，a 为未知参数；整个返回值仍未知，但子表达式 k 可以替换为常量特征。第 3 节分支示例中，x 的 1 和 2 合流为 Unknown。

求值遵循 Java int32 有符号回绕、除法向零截断、余数符号规则及 MIN_VALUE/-1 回绕。除数为零标为 DEFINITELY_THROWING，未知除数可能标为 MAY_THROW。分析保存收敛后的表达式求值状态；不建立异常 CFG。特别地，初始化与未初始化路径合流后成为 Unknown，并不保留独立的 may-uninitialized 位，因此不能把 Unknown 或非空 RD 事实解释为确定初始化。增强过滤另外采用保守的未初始化声明检查。

## 6. 增强特征与方法匹配

### 6.1 CFG 与 Def-Use 特征

[semantic_features.py](src/codeclone/semantic_features.py) 统计可达 CFG 的归一化节点和带标签边；不将源码位置或变量名称作为特征。Entry/Exit 节点不计入节点特征，Entry 发出的边排除，进入 Exit 的边保留。节点与边分别用余弦比较，CFG combined 为可用分量的算术平均。

Def-Use 频率键包含定义生产者类别、运算符或参数位置、同节点/异节点关系，以及使用上下文、运算符和操作数角色。这样既减少重命名的干扰，又保留部分数据依赖差异。存在可达无定义读时，DU 证据不可用。双方均无某类特征时，静态特征比较标为不可用；一侧空而另一侧非空且分析有效时为 0。频率向量不是图同构判定，不能保证区分所有依赖关系。

### 6.2 Liveness-aware 投影

死值不意味着语句无副作用。例如 `int unused=10/a;` 即使结果无人读取，a 为 0 时仍可能抛出异常。因此增强特征只对满足以下条件的可达局部声明或简单赋值进行一次保守投影：写入值不活跃、表达式属于支持的纯标量形式、读证据有效、收敛后所有相关求值状态为 NORMAL，并通过保守初始化检查。缺失证据或可能异常时保留。

过滤的是原有 Def-Use 特征证据，不修改源码、CFG 或分析事实，不进行迭代死代码消除。实际 C04-P01 的 `unused=a+b` 被过滤，而 C09-P01 的 `unused=10/a` 被保留。这将 Liveness 的结果与 Constant Propagation 的求值安全性结合起来。

### 6.3 Constant-aware Expression

原始表达式特征统计可达 return 和条件根表达式，键保留上下文、类型、运算符、操作数顺序、参数位置及通用局部变量角色。增强版本仅折叠收敛后具有类型化常量且求值 NORMAL 的子树。不会重复统计已拆分的短路条件父表达式。

实际 C05-P01（[A](benchmarks/controlled_v1/sources/C05-P01_A.java)、[B](benchmarks/controlled_v1/sources/C05-P01_B.java)）的方法体分别为：

```java
int k=4; return a+k;
```

```java
return a+4;
```

两者归一化后均具有 `RETURN: ADD(PARAM_0, CONST_INT(4))` 的概念结构（此处为可读示意，不是序列化键的逐字输出）。原始表达式相似度为 0，增强后为 1。局部变量角色的泛化也可能丢失关系，因此此特征不构成等价证明。

### 6.4 方法匹配

[semantic_file_analysis.py](src/codeclone/semantic_file_analysis.py) 首先计算方法体 GENERIC Token n-gram 候选分数，默认阈值 0.50，按分数降序及确定性规则贪心选择一对一匹配。构造器及无方法体成员不作为普通方法候选；不支持静态分析的具体方法仍可参与词法匹配。

SEMANTIC_ASSISTED 在相同 Token 阶段之后，仅检查剩余未匹配方法：要求支持的直线标量控制流、兼容签名、完整分析、有效读、正常求值，以及相同的安全常量感知返回特征。含通用局部角色等不足以支持保守匹配的候选不被接纳。Fallback 保留实际 Token 分数，不将其改写为 1。算法不是全局最优二分匹配，也不证明行为等价。

### 6.5 文件级证据聚合

对于某一独立指标，设两文件可参与匹配的方法数为 m、n，选中方法对中该指标可用的数量为 p，分数为 $s_i$：

$$M=\frac{\sum_{i=1}^{p}s_i}{p},\quad C=\frac{2p}{m+n},\quad E=\frac{2\sum_{i=1}^{p}s_i}{m+n}.$$

M 为 matched mean，C 为 evidence coverage，E 为 file evidence score。p=0 时 M、E 不可用；分母为零时覆盖率不可用。不支持的具体方法仍计入适用方法分母。比如两侧各两个方法，仅一个方法对具有 1.0 的可用分数，则 M=1、C=0.5、E=0.5。此例为公式说明。系统不将各指标合并为全局加权分数。

## 7. 系统实现与使用

[analysis.py](src/codeclone/analysis.py) 的 `prepare_java_source` 每侧解析一次，复用 Token、AST-like 特征及可选的静态分析结果；[semantic_analyzer.py](src/codeclone/semantic_analyzer.py) 为每个支持的方法准备 CFG、RD、DU、Liveness、CP 和特征。`compare_prepared_sources` 复用准备结果，批量分析无需每次重新求解同一方法。[batch_analyzer.py](src/codeclone/batch_analyzer.py) 支持递归目录比较，默认穷举；可选词法筛选会跳过完整比较，因此不用于本次正式实验。

安装（Python 3.12）：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-lock.txt
python -m pip install --no-deps -e .
```

```bash
python -m codeclone compare examples/original/Calculator.java examples/renamed/CalculatorRenamed.java --static-analysis --matching-mode semantic-assisted
python -m codeclone batch examples --static-analysis --matching-mode semantic-assisted --output batch-v2.json
python -m streamlit run app.py
```

[CLI](src/codeclone/cli.py) 默认保持传统分析，显式开启静态分析后使用 JSON schema v2；[Web UI](app.py) 默认开启静态分析与增强匹配，支持 Pairwise、Batch、源码高亮、方法详情和 JSON 导出。用户可查看 CFG、RD、DU、活跃性、常量传播及过滤折叠证据。不可用数值在 JSON 中为 null；输入或配置变化会隐藏过期结果。源码高亮按 UTF-8 字节区间切片并进行 HTML 转义。

资源限制包括每文件 1 MiB、5,000 Token、批量 50 文件、每对 4,000,000 DP cells、10,000 局部匹配；每方法 CFG 2,000 节点、5,000 边，定义 2,000，读和 DU 边各 20,000，候选方法矩阵 10,000。超限显式报告，不将截断事实作为完整结果。

## 8. 实验设计与结果

### 8.1 数据集与方法

冻结生产版本为 `v1.0.0`，提交 `b45d04cc842702e11c2ad0697d8ad05e09bef769`。受控数据集包含 100 对、200 个 Java 源文件，十类各十对；60 对构造等价、30 对行为不同、9 对关系未指定、1 对不适用。199 个可解析源文件通过 javac 编译，30 个行为差异见证通过验证。数据集是人工受控样本，不是实际克隆基准。

| 类别 | 变换 |
|---|---|
| C01 | 完全相同或格式、注释等变化 |
| C02 | 标识符重命名 |
| C03 | 独立声明重排 |
| C04 | 纯计算死值插入 |
| C05 | 等价常量改写 |
| C06 | 数据依赖或操作数变化 |
| C07 | 等价控制流改写 |
| C08 | 行为不同的常量修改 |
| C09 | 潜在异常死值插入 |
| C10 | 不支持、空证据、非法输入等边界 |

Level A 使用独立标注的方法对应关系直接比较准备后的方法特征，避免自动匹配遗漏干扰特征评价；Level B 使用系统实际选择的方法对，不强制对应关系。配置 A 为传统分析，B 为静态分析加 TOKEN_ONLY，C 为静态分析加 SEMANTIC_ASSISTED。主实验 GENERIC、保留字面量、n=3、局部最小匹配长度15、方法阈值0.50、关闭筛选。E1 单独比较三种归一化模式。缺失值不填零；消融使用共同可用样本。100 对全部记录，99 对有效完成，唯一失败为预设非法 C10-P09，无意外失败。

图表来自冻结正式结果，完整数值见[实验统计表](benchmarks/report_materials_v1/result_tables.md)，生成脚本与数据见[报告材料](benchmarks/report_materials_v1/README.md)。以下均为描述性结果，未进行统计显著性检验。

### 8.2 E1：归一化

![E1](benchmarks/report_materials_v1/figures/figure1_identifier_normalization.svg)

C02 的 RAW LCS、N-gram 均值分别为 0.6987、0.1633，GENERIC 和 CONSISTENT 均恢复为 1（每组 n=10）。C01 的 RAW 均值为 0.9730、0.9429，归一化后均为 1。这说明归一化对本组词法变换有效，并不证明重命名后的任意程序等价。

### 8.3 E2：控制流结构

![E2](benchmarks/report_materials_v1/figures/figure2_control_flow.svg)

C07 的 AST 节点/边均值为 0.9841/0.9346，CFG 节点/边/综合为 0.8091/0.6918/0.7505。C01 控制组全部为 1；C08 行为不同但 AST 和 CFG 均为 1。各组 n=10。CFG 对结构改写更敏感，但这种敏感性也会降低等价程序分数。C07 没有行为不同样本，不能声称完成该类别内部的正负区分。

### 8.4 E3：数据依赖

![E3](benchmarks/report_materials_v1/figures/figure3_data_dependence.svg)

| 类别（各10对） | LCS | N-gram | AST node | AST edge | DU | Live DU |
|---|---:|---:|---:|---:|---:|---:|
| C03 | .9127 | .9834 | 1 | 1 | 1 | 1 |
| C06 | .9947 | .9922 | .9992 | .9972 | .7497 | .6403 |

数据依赖特征对独立重排保持一致，并在 C06 平均上更敏感地反映依赖修改。不过 C06-P07 的 `x=a*2; y=b*3; return x-y;` 与 `return y-x;` 在 Level A 特征上发生碰撞，DU 和增强 DU 均为 1。生产者类别及通用局部角色的抽象可能无法区分两个相似生产者的交换。

### 8.5 E4：活跃性消融

![E4](benchmarks/report_materials_v1/figures/figure4_liveness_ablation.svg)

| 类别 | 原始 DU | 增强 DU | 配对平均增量 | 目标语句决策 |
|---|---:|---:|---:|---|
| C04 (10) | .8797 | 1 | +.12028 | 过滤 10/10 |
| C09 (10) | .7155 | .7155 | 0 | 保留 10/10，错误过滤 0/10 |

C04 十对全部提高，C09 十对全部不变。目标语句统计按实际插入位置核对，不将其他语句的过滤计为成功。这验证了当前受控样本上的保守投影设计，而不是对所有 Java 死代码删除安全性的证明。

### 8.6 E5：常量传播消融

![E5](benchmarks/report_materials_v1/figures/figure5_constant_ablation.svg)

C05 十对原始表达式均值 0，增强后 1，记录十个折叠事件；C08 十对均值保持 0.2333，无折叠事件。C08-P07 的 `int x=a+10; return x-b;` 与 `int x=a+11; return x-b;` 仍获得两种表达式分数 1，因为返回表达式中的 x 无法传播为已知常量，且特征不完整展开其生产表达式。这是明确的失败案例。

### 8.7 E6：增强方法匹配

![E6](benchmarks/report_materials_v1/figures/figure6_matching_overall.svg)

| 模式 | 找回 | 遗漏 | 召回率 | 平均匹配覆盖率 |
|---|---:|---:|---:|---:|
| TOKEN_ONLY | 65 | 34 | .6566 | .6616 |
| SEMANTIC_ASSISTED | 75 | 24 | .7576 | .7626 |

分母为 99 个有效输入的预设目标对应关系。新增十个正确对应均来自 C05，实际 Token 分数为 .1026–.2981，低于 .50；Fallback 新增非目标匹配为 0。两种模式均在 C10-P03 选择一个非预设目标的 helper 方法，因此不能宣称整个匹配系统没有错误。这里的正确性是相对于实验目标对应关系而言，不是行为等价判定。

![E6 categories](benchmarks/report_materials_v1/figures/figure6_matching_by_category.svg)

### 8.8 E7：受控行为区分

仅使用 60 对构造等价和 30 对行为不同样本。11 个指标均有完整的共同 90 对分数。ROC-AUC 为随机选取正负样本时正样本分数更高的概率估计，相同分数计半分：

$$AUC=\frac{\sum_{p,n}(\mathbf1[s_p>s_n]+0.5\mathbf1[s_p=s_n])}{N_+N_-}.$$

![E7](benchmarks/report_materials_v1/figures/figure7_controlled_discrimination_auc.svg)

| 特征 | AUC | TP/FP/TN/FN（阈值 .50） | F1 |
|---|---:|---|---:|
| Token LCS | .4986 | 60/30/0/0 | .8000 |
| Token N-gram | .5714 | 60/30/0/0 | .8000 |
| AST node | .4983 | 60/30/0/0 | .8000 |
| AST edge | .5006 | 60/30/0/0 | .8000 |
| CFG node | .4739 | 50/30/0/10 | .7143 |
| CFG edge | .3308 | 35/29/1/25 | .5645 |
| CFG combined | .3494 | 50/30/0/10 | .7143 |
| DU | .6375 | 58/29/1/2 | .7891 |
| Live DU | .7003 | 58/29/1/2 | .7891 |
| Raw expression | .5956 | 50/19/11/10 | .7752 |
| Constant-aware expression | .6844 | 60/19/11/0 | .8633 |

Liveness 增强的 AUC 增量为 .06278，但固定阈值下 F1 不变；常量增强的 AUC 增量为 .08889，F1 提升。CFG combined AUC 低于随机排序参考水平，说明结构相似并非行为相似。传统指标在 .50 阈值下全部预测正类，F1=.8 也不能说明其区分能力强。未根据结果调整阈值。此实验不是现实代码克隆分类准确率评价。

### 8.9 E8：运行开销

![E8](benchmarks/report_materials_v1/figures/figure8_runtime.svg)

环境为 Python 3.12.3、WSL2 Linux、Intel Core Ultra 7 155H。99 对有效程序分别在三配置下进行一次不计时预热、五次测量，配置顺序轮换。使用 perf_counter_ns，排除文件 I/O、javac、序列化和绘图。完整分析包含准备与比较，prepared comparison 只计已准备结果的比较。

| 配置 | 完整分析中位数 ms | 复用后比较中位数 ms | 完整配对开销比中位数 | 复用后配对开销比中位数 |
|---|---:|---:|---:|---:|
| A | .9050 | .2455 | 1 | 1 |
| B | 4.0009 | .3561 | 4.4910 | 1.4133 |
| C | 3.7908 | .3442 | 4.3191 | 1.4149 |

![E8 ratios](benchmarks/report_materials_v1/figures/figure8_paired_overhead.svg)

开销比先按每对程序的测量中位数计算，再取比值的中位数，不是总体中位数相除。静态分析增加完整分析成本，但准备结果复用减少了比较阶段开销。B/C 的小幅时间差不足以证明增强匹配更快。本次仅为小规模合成程序的测量，不推断大型真实项目性能。

## 9. 验证与局限性

冻结版本的生产测试 369 项全部通过，覆盖解析、归一化、局部匹配、绑定、CFG、数据流求解、三种分析、增强特征、方法匹配、CLI 和 UI。实验框架另有 12 项测试，报告材料通过 428 项验证检查。测试验证预期行为与边界条件，不是对整个 Java 语言的形式化正确性证明。正式结果保留原始记录、统计、日志及校验清单；图表可从既有结果生成，不需要重跑计时。

```bash
python -m pytest -v
python -m pytest -q benchmarks/evaluation_v1/tests
python -m pip check
python benchmarks/controlled_v1/validate_dataset.py
```

复现实验需使用冻结实现及相同数据集，详见[实验框架](benchmarks/evaluation_v1/README.md)。重新执行正式实验会产生新的运行记录，计时不要求逐位一致：

```bash
python benchmarks/evaluation_v1/run_evaluation.py --formal
```

主要局限如下：

- 分析限于过程内标量子集，流敏感但路径不敏感；没有堆、指针/别名、动态分派、过程间分析或完整异常控制流。
- 解析成功不等于 Java 类型正确或确定初始化；初始化保护是保守工程策略，可能保留本可忽略的计算。
- CFG、DU、表达式频率特征均会碰撞；未保留完整图结构或所有变量关系。C06-P07、C08-P07 是实际反例。
- 方法匹配采用固定阈值和贪心策略，非最优分配；增强回退仅覆盖严格限定的情形。
- 数据集为人工构造，未在真实大型代码库或通用克隆标注基准上验证；不能据此推断抄袭、作者身份、意图或一般语义等价。
- 运行时间受硬件、宿主负载及程序规模影响；资源限制也会造成证据不可用。

## 10. 结论

本项目将课程中的 CFG、抽象域、数据流方程与不动点求解落实到可运行的 Java 源码比较工具中。实验显示，Def-Use 可在受控依赖变换下补充词法和语法证据，Liveness 与常量求值结合可减少部分无关计算干扰，Constant Propagation 可改善常量改写的表达式特征并恢复遗漏方法对应关系。负面结果同时表明，没有单一特征足以承担通用行为等价判断。后续可探索更精细的依赖图表示、异常与别名分析、全局匹配及真实克隆基准评估。

## 参考资料

- 课程讲授的控制流图、数据流分析、抽象解释及不动点求解相关内容（课程讲义）。
- [Tree-sitter documentation](https://tree-sitter.github.io/tree-sitter/)：源码解析基础设施。
- [Java Language Specification, Chapter 15: Expressions](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html)：表达式与整数运算语义参考。
- [项目设计文档](docs/DESIGN.md)、[数据集说明](benchmarks/controlled_v1/README.md)、[实验框架](benchmarks/evaluation_v1/README.md)：本项目实现及实验依据。
