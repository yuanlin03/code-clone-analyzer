# CodeClone Analyzer

面向 Java 源码的代码相似性分析课程项目。系统组合词法、语法结构、局部代码片段和过程内静态分析证据；它不编译或执行 Java，也不输出抄袭判定。

> **项目报告：** [REPORT.md](REPORT.md)（中文，含系统设计、算法、正式实验结果和局限性）

## 主要功能

- **词法与语法比较：** LCS、Token N-gram、AST-like 节点/边频率，以及局部连续克隆片段。
- **静态分析：** 作用域变量绑定、控制流图（CFG）、到达定义（RD）、定义使用链（DU）、活跃变量分析和常量传播（CP）。
- **文件级比较：** `TOKEN_ONLY` 与保守的 `SEMANTIC_ASSISTED` 方法匹配，分别报告各项指标及证据覆盖率，不合成为单一总分。
- **使用方式：** 命令行批量/成对比较，以及 Streamlit Pairwise 和 Batch 页面。

正式受控实验中，99 个有效输入对的目标方法对应关系召回率从 `TOKEN_ONLY` 的 65/99（0.6566）提高到 `SEMANTIC_ASSISTED` 的 75/99（0.7576）。该结果仅描述本项目构造的数据集，不代表真实代码库上的通用准确率。完整结果和方法见[报告](REPORT.md#8-实验设计与结果)。

## 安装

要求 Python 3.12。`javac` 仅用于数据集验证，不参与分析器运行。以下命令在仓库根目录执行：

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-lock.txt
python -m pip install --no-deps -e .
```

锁定依赖包含 Streamlit。也可按项目 extras 安装：`python -m pip install -e '.[web]'`。

## 快速开始

传统成对比较和目录批量比较：

```sh
python -m codeclone compare examples/original/Calculator.java examples/renamed/CalculatorRenamed.java
python -m codeclone batch examples --screen --output batch.json
```

启用静态分析和语义辅助匹配：

```sh
python -m codeclone compare A.java B.java \
  --static-analysis --matching-mode semantic-assisted \
  --method-match-threshold 0.50 --output pair.json
python -m codeclone batch examples --static-analysis \
  --matching-mode semantic-assisted --output batch.json
```

运行 `python -m codeclone --help`、`compare --help` 或 `batch --help` 查看所有参数。`SEMANTIC_ASSISTED` 不改变实际 Token 分数；其回退候选受到常量返回特征、签名、控制流、读取有效性和非抛出条件限制。

默认程序化配置和 CLI 保持传统分析；CLI 需显式传入 `--static-analysis`。启用静态分析时 JSON schema v2 会保留方法清单、匹配准入信息、独立指标和诊断；未启用时默认 schema v1。不可用数值写为 JSON `null`。批量筛选可能跳过部分文件对，评估语义辅助发现时应使用穷举模式。

## Web UI

```sh
streamlit run app.py
```

打开 Streamlit 显示的本机地址即可使用 Pairwise 与 Batch 页面。UI 默认启用静态分析和 `SEMANTIC_ASSISTED`；可在侧边栏调整。

Pairwise 支持 UTF-8 文件上传、粘贴源码和项目示例，并可展开查看保留的 CFG、RD、DU、活跃性和常量传播信息。Batch 支持多个文件或示例集；筛选模式可能略过完整比较。输入或配置变化后，界面会隐藏过期结果。

文件级静态指标分别报告匹配方法均值、证据覆盖率和覆盖率调整后的文件证据；缺失证据不当作零。定义和聚合公式见[报告第 6 节](REPORT.md#6-增强特征与方法匹配)。

## 架构与资料

源码按解析与 Token 化、词法/语法分析、IR 与变量绑定、CFG/数据流分析、特征与文件级匹配、CLI/UI 分层。核心实现位于 [`src/codeclone/`](src/codeclone/)，系统设计见 [`docs/DESIGN.md`](docs/DESIGN.md)。

- [受控数据集及标签说明](benchmarks/controlled_v1/README.md)
- [评估框架、指标定义与复现说明](benchmarks/evaluation_v1/README.md)
- [正式实验原始结果与日志](benchmarks/evaluation_v1/results/formal_20261214T081914Z/)
- [报告图表、表格与材料验证器](benchmarks/report_materials_v1/README.md)
- [Java 示例说明](examples/README.md)

## 验证与实验复现

生产测试和评估框架测试分别运行：

```sh
python -m pytest -q
python -m pytest -q benchmarks/evaluation_v1/tests
python benchmarks/controlled_v1/validate_dataset.py
python benchmarks/evaluation_v1/validate_results.py benchmarks/evaluation_v1/results/formal_20261214T081914Z
python benchmarks/report_materials_v1/validate_report_materials.py
```

正式实验框架及其配置见[评估说明](benchmarks/evaluation_v1/README.md)。复现正式运行会新增结果目录并重新计时；报告图表则可从既有正式结果重新生成，命令见[报告材料说明](benchmarks/report_materials_v1/README.md)。

## 支持范围与限制

静态标量分析面向普通过程内方法中的 `int`/`boolean` 参数和局部变量、选定表达式、赋值、分支及基本循环。它不提供完整 Java 类型检查、确定赋值检查、异常边、堆/别名或过程间分析。字段、数组、方法调用、对象创建、lambda、匿名类、`switch`、异常处理、增强 `for`、`do/while` 和带标签跳转不能获得完整标量分析；部分方法仍可参与方法清点和 Token 匹配。频率特征可能碰撞，分数不证明语义等价。更多边界及反例见[报告第 9 节](REPORT.md#9-验证与局限性)。
