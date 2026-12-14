"""Streamlit presentation layer for CodeClone Analyzer."""

import hashlib
import json
from pathlib import Path
import tempfile

import streamlit as st

from codeclone.analysis import (
    AnalysisConfig, PairAnalysisResult, compare_prepared_sources,
    prepare_java_source,
)
from codeclone.batch_analyzer import BatchAnalysisResult, analyze_directory
from codeclone.cli import _batch_payload, _batch_payload_v2, _pair_payload, _pair_payload_v2
from codeclone.clone_detector import extract_source_fragment
from codeclone.normalization import IdentifierMode, NormalizationConfig
from codeclone.parser import JavaSyntaxError
from codeclone.resources import ResourceLimitError, ResourceLimits
from codeclone.semantic_file_analysis import MethodMatchingMode
from codeclone.ui_helpers import decode_java_uploads, highlighted_source_html


ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples"
_DEMO_PAIRS = {
    "原始版本 vs 重命名版本": (EXAMPLES / "original/Calculator.java", EXAMPLES / "renamed/CalculatorRenamed.java"),
    "原始版本 vs 插入语句版本": (EXAMPLES / "original/Calculator.java", EXAMPLES / "inserted/CalculatorInserted.java"),
    "原始版本 vs 格式变化版本": (EXAMPLES / "original/Calculator.java", EXAMPLES / "formatting/CalculatorFormatted.java"),
}
_INLINE_DEMOS = {
    "Constant expression rewrite · 6 should match 2*3": (
        "class A { int f(int x){int a=2;int b=3;return x+a*b;} }",
        "class B { int g(int x){return x+6;} }",
    ),
    "Different constants · 6 versus 7": (
        "class A { int f(int x){return x+2*3;} }",
        "class B { int g(int x){return x+7;} }",
    ),
    "Variable renaming": (
        "class A { int f(int a){int x=a+1;int y=x*2;return y;} }",
        "class B { int g(int p){int u=p+1;int v=u*2;return v;} }",
    ),
    "Independent declaration reordering": (
        "class A { int f(int a,int b){int x=a+1;int y=b*2;int z=x-y;return z;} }",
        "class B { int g(int p,int q){int v=q*2;int u=p+1;int w=u-v;return w;} }",
    ),
    "Different data dependence": (
        "class A { int f(int a){int x=a+1;int y=x*2;return y;} }",
        "class B { int g(int a){int x=a+1;int y=a*2;return y;} }",
    ),
    "Pure dead-value insertion": (
        "class A { int f(int a){int x=a+1;return x;} }",
        "class B { int g(int a){int x=a+1;int z=a*100;return x;} }",
    ),
    "Potentially throwing insertion": (
        "class A { int f(int a){int x=a+1;return x;} }",
        "class B { int g(int a){int x=a+1;int z=10/a;return x;} }",
    ),
    "Unsupported field access": (
        "class A { int f(int x){return this.value+x;} }",
        "class B { int g(int x){return x+1;} }",
    ),
    "Multiple reordered methods": (
        "class A { int twice(int x){return x*2;} int sum(int a,int b){return a+b;} }",
        "class B { int add(int p,int q){return p+q;} int doubleIt(int n){return n*2;} }",
    ),
}
_DEMO_DESCRIPTIONS = {
    "Constant expression rewrite · 6 should match 2*3": "Expected: token gate may reject; constant-aware return features can admit the supported pair.",
    "Different constants · 6 versus 7": "Expected: typed constant values differ, so constant-aware fallback rejects.",
    "Variable renaming": "Expected: generic token and normalized parameter roles reduce sensitivity to renaming.",
    "Independent declaration reordering": "Expected: def-use roles can remain stable when independent declarations move.",
    "Different data dependence": "Expected: similar syntax can have different producer-to-use relationships.",
    "Pure dead-value insertion": "Expected: liveness-aware projection may filter the pure dead computation.",
    "Potentially throwing insertion": "Expected: the dead value remains visible, but MAY_THROW prevents filtering.",
    "Unsupported field access": "Expected: lexical matching remains possible while scalar analysis reports unsupported.",
    "Multiple reordered methods": "Expected: file-level matching can pair methods independently of declaration order.",
}
_METRIC_LABELS = {
    "cfg_node_similarity": "CFG node similarity",
    "cfg_edge_similarity": "CFG edge similarity",
    "cfg_similarity": "CFG similarity",
    "def_use_similarity": "Def-use similarity",
    "liveness_aware_def_use_similarity": "Liveness-aware def-use similarity",
    "raw_expression_similarity": "Raw expression similarity",
    "constant_aware_expression_similarity": "Constant-aware expression similarity",
}


def _read_source(path: Path) -> str:
    with path.open("r", encoding="utf-8", errors="strict", newline="") as handle:
        return handle.read()


def _span_text(source: str, span) -> str:
    if span is None:
        return ""
    try:
        raw = source.encode("utf-8")[span.start_byte:span.end_byte].decode("utf-8")
    except (UnicodeDecodeError, AttributeError):
        return ""
    return raw[:240] + ("…" if len(raw) > 240 else "")


def _display_number(value):
    return "N/A" if value is None else value


def _bounded_table(rows, key: str, page_size: int = 100) -> None:
    rows = list(rows)
    if len(rows) <= page_size:
        st.dataframe(rows, hide_index=True, width="stretch")
        return
    pages = (len(rows) + page_size - 1) // page_size
    page = int(st.number_input(f"Details page · {key}", min_value=1, max_value=pages,
                               value=1, step=1, key=f"detail_page_{key}"))
    start = (page - 1) * page_size
    st.caption(f"Showing rows {start + 1}–{min(start + page_size, len(rows))} of {len(rows)}")
    st.dataframe(rows[start:start + page_size], hide_index=True, width="stretch")


def _fact_text(fact, variable_names=None) -> str:
    if fact is None:
        return "N/A"
    if isinstance(fact, (set, frozenset)):
        values = []
        for item in sorted(fact, key=repr):
            if hasattr(item, "variable") and hasattr(item, "kind"):
                name = (variable_names or {}).get(item.variable, str(item.variable))
                values.append(f"{item.id.index}:{item.kind.value}({name})")
            elif hasattr(item, "index"):
                values.append((variable_names or {}).get(item, str(item)))
            else:
                values.append(str(item))
        return "{ " + ", ".join(values) + " }"
    if hasattr(fact, "reachable") and hasattr(fact, "values"):
        if not fact.reachable:
            return "UNAVAILABLE / bottom"
        rows = []
        for variable, value in fact.values:
            name = (variable_names or {}).get(variable, str(variable))
            if hasattr(value, "value"):
                rendered = repr(value.value)
            elif hasattr(value, "type_name"):
                rendered = f"{type(value).__name__}({value.type_name})"
            else:
                rendered = type(value).__name__
            rows.append(f"{name}={rendered}")
        return "{ " + ", ".join(rows) + " }"
    return str(fact)


def _reaching_fact_text(fact, reaching, variable_names) -> str:
    if fact is None:
        return "N/A"
    labels = []
    for ident in sorted(fact, key=lambda item: item.index):
        definition = reaching.definitions_by_id[ident]
        name = variable_names.get(definition.variable, str(definition.variable))
        labels.append(f"{ident.index}:{definition.kind.value}({name})")
    return "{ " + ", ".join(labels) + " }"


def _show_method_evidence(entry, source: str, label: str) -> None:
    semantic = entry.semantic
    if semantic is None or semantic.cfg is None:
        st.info("此方法没有可供检查的完整静态分析工件。")
        st.write({"状态": entry.kind.value, "诊断": entry.diagnostics})
        return
    method = semantic.method_ir
    variable_names = {item.id: f"{item.name} [{item.id.index}]" for item in method.variables}
    definitions = {}
    st.caption(f"{label} · {method.id.signature} · {semantic.status.value}")
    st.caption(
        "Family status: "
        f"liveness={semantic.liveness_status.value}; "
        f"liveness-aware={semantic.liveness_aware_status.value}; "
        f"constant-propagation={semantic.constant_propagation_status.value}; "
        f"raw-expression={semantic.raw_expression_status.value}; "
        f"constant-aware={semantic.constant_aware_status.value}"
    )
    cfg = semantic.cfg
    edges_by_node = {}
    for edge in cfg.edges:
        edges_by_node.setdefault(edge.source, []).append(edge)
    st.markdown("##### Control-flow graph")
    _bounded_table([
        {"Node": node.id, "Kind": node.kind.value,
         "Reachable": node.id in cfg.reachable_node_ids,
         "Span": _span_text(source, node.span),
         "Successors": ", ".join(f"{edge.kind.value}→{edge.target}" for edge in edges_by_node.get(node.id, ())),
         "Reads": ", ".join(variable_names.get(item.variable, str(item.variable)) for item in node.effects.reads),
         "Writes": ", ".join(variable_names.get(item.variable, str(item.variable)) for item in node.effects.writes)}
        for node in cfg.nodes
    ], f"cfg_{method.id.index}")

    if semantic.reaching_definitions is not None:
        rd = semantic.reaching_definitions
        definitions = rd.definitions_by_id
        st.markdown("##### Reaching definitions")
        _bounded_table([
            {"Node": node.id,
             "IN": _reaching_fact_text(rd.in_facts[node.id].value, rd, variable_names),
             "OUT": _reaching_fact_text(rd.out_facts[node.id].value, rd, variable_names)}
            for node in cfg.nodes
        ], f"rd_{method.id.index}")
        st.caption("Definition universe: " + "; ".join(
            f"{item.id.index}: {item.kind.value} {variable_names.get(item.variable)} @ {_span_text(source, item.span)}"
            for item in rd.definitions))

    if semantic.def_use is not None:
        du = semantic.def_use
        st.markdown("##### Def-use chains")
        _bounded_table([
            {"Definition": f"{edge.definition_id.index}:{definitions[edge.definition_id].kind.value}",
             "Use": f"{edge.use_id.index}:{du.uses[edge.use_id.index].context}",
             "Variable": variable_names.get(du.uses[edge.use_id.index].variable),
             "Operand path": du.uses[edge.use_id.index].operand_path,
             "Use span": _span_text(source, du.uses[edge.use_id.index].span)}
            for edge in du.edges
        ], f"du_{method.id.index}")
        if du.uses_without_definitions:
            st.warning(f"Reachable uses without definitions: {len(du.uses_without_definitions)}")

    if semantic.liveness is not None:
        live = semantic.liveness
        st.markdown("##### Live variables")
        uses = {item.node_id: item for item in live.node_use_def}
        _bounded_table([
            {"Node": node.id,
             "USE": _fact_text(uses[node.id].use, variable_names),
             "DEF": _fact_text(uses[node.id].define, variable_names),
             "IN": _fact_text(live.in_facts[node.id].value, variable_names),
             "OUT": _fact_text(live.out_facts[node.id].value, variable_names)}
            for node in cfg.nodes
        ], f"live_{method.id.index}")
        _bounded_table([
            {"Node": item.node_id, "Variable": variable_names.get(item.variable),
             "Dead value candidate": item.dead_value_candidate,
             "Value live after": item.value_live_after,
             "Source": _span_text(source, item.span)}
            for item in live.write_liveness
        ], f"writes_{method.id.index}")
    if semantic.liveness_aware_features is not None:
        live_features = semantic.liveness_aware_features
        st.markdown("##### Feature-only filtering decisions")
        _bounded_table([
            {"Node": item.node_id, "Filtered": item.filtered,
             "Reason": item.reason, "Source": _span_text(source, item.span)}
            for item in live_features.candidate_explanations
        ], f"filter_{method.id.index}")

    if semantic.constant_propagation is not None:
        cp = semantic.constant_propagation
        st.markdown("##### Constant propagation")
        _bounded_table([
            {"Node": node.id,
             "IN": _fact_text(cp.in_facts[node.id].value, variable_names),
             "OUT": _fact_text(cp.out_facts[node.id].value, variable_names)}
            for node in cfg.nodes
        ], f"cp_{method.id.index}")
        _bounded_table([
            {"Node": item.node_id, "Expression": _span_text(source, item.span),
             "Value": (repr(item.evaluation.value.value)
                      if hasattr(item.evaluation.value, "value") else
                      f"{type(item.evaluation.value).__name__}"
                      + (f"({item.evaluation.value.type_name})"
                         if hasattr(item.evaluation.value, "type_name") else "")),
            "Evaluation status": item.evaluation.status.value,
            "Diagnostics": "; ".join(diag.message for diag in item.evaluation.diagnostics)}
            for item in cp.expression_observations
        ], f"observations_{method.id.index}")
    if semantic.constant_aware_expression_features is not None:
        st.markdown("##### Constant-aware folding evidence")
        _bounded_table([
            {"Node": item.node_id, "Context": item.context,
             "Constant feature": repr(item.constant), "Source": _span_text(source, item.span),
             "Reason": item.reason}
            for item in semantic.constant_aware_expression_features.folds
        ], f"folds_{method.id.index}")
    for family, result_obj in (("reaching definitions", semantic.reaching_definitions),
                               ("liveness", semantic.liveness),
                               ("constant propagation", semantic.constant_propagation)):
        if result_obj is not None:
            stats = result_obj.stats
            st.caption(f"{family}: converged={result_obj.converged}; pops={stats.worklist_pops}; "
                       f"transfers={stats.transfer_evaluations}; joins={stats.binary_joins}; "
                       f"changes={stats.propagated_fact_changes}")


def _show_static_analysis(result: PairAnalysisResult, source_a: str, source_b: str,
                          prepared_a=None, prepared_b=None) -> None:
    static = result.static_analysis
    st.header("Static Program Analysis")
    if static is None:
        st.info("静态程序分析已关闭。")
        return
    threshold = (prepared_a.config.method_matching_threshold if prepared_a is not None else None)
    threshold_label = "N/A" if threshold is None else f"{threshold:.2f}"
    st.caption(f"状态：{static.status.value} · 方法匹配：{static.matching_mode.value} · Token 阈值：{threshold_label}")
    left, right, symmetric = st.columns(3)
    left.metric("方法匹配覆盖 A", "N/A" if static.coverage_a is None else f"{static.coverage_a:.2%}")
    right.metric("方法匹配覆盖 B", "N/A" if static.coverage_b is None else f"{static.coverage_b:.2%}")
    symmetric.metric("对称覆盖", "N/A" if static.symmetric_coverage is None else f"{static.symmetric_coverage:.2%}")
    st.dataframe([
        {"Source": label, "Inventoried": coverage.total_inventoried,
         "Eligible concrete": coverage.eligible_concrete, "Supported scalar": coverage.supported_scalar,
         "Unsupported": coverage.unsupported_concrete, "Resource-limited": coverage.resource_limited,
         "Matched": coverage.matched, "Unmatched": coverage.unmatched}
        for label, coverage in (("A", static.source_a), ("B", static.source_b))
    ], hide_index=True, width="stretch")
    st.caption("File evidence is coverage-adjusted measured evidence, not a prediction of unavailable similarities.")
    def metric_diagnostics(name, aggregation):
        if not static.selected_pairs:
            return "no selected method pairs" if aggregation.available_pair_count == 0 else "N/A"
        statuses = []
        for pair in static.selected_pairs:
            evidence = getattr(pair.semantic_comparison, name, None)
            if evidence is not None:
                statuses.append((evidence.status.value, evidence.reason))
        unavailable = [reason for status, reason in statuses if status != "available" and reason]
        if not aggregation.available_pair_count:
            return "; ".join(dict.fromkeys(unavailable)) or "no numeric evidence"
        return (f"{aggregation.available_pair_count}/{len(static.selected_pairs)} pairs available"
                + ("; " + "; ".join(dict.fromkeys(unavailable)) if unavailable else ""))
    st.dataframe([
        {"Metric": _METRIC_LABELS.get(name, name), "Matched mean": _display_number(value.matched_mean),
         "Evidence coverage": _display_number(value.evidence_coverage),
         "File evidence score": _display_number(value.file_evidence_score),
         "Available pairs": value.available_pair_count,
         "Denominator methods": value.eligible_method_denominator,
         "Evidence status / diagnostics": metric_diagnostics(name, value)}
        for name, value in static.metrics.items()
    ], hide_index=True, width="stretch")
    st.caption(
        "Matched mean averages available scores among selected method pairs. "
        "Evidence coverage is the share of eligible methods represented by available pairs. "
        "File evidence score combines both over the eligible method denominator; N/A means no numeric evidence."
    )
    if static.diagnostics:
        with st.expander("Static analysis diagnostics", expanded=False):
            st.write(list(static.diagnostics))
    selected = []
    prepared_lookup = []
    for side, prepared in (("A", prepared_a), ("B", prepared_b)):
        if prepared is not None and prepared.static_analysis is not None:
            prepared_lookup.append((side, prepared.static_analysis))
    st.subheader("Method matching")
    if static.selected_pairs:
        entries_a = ({entry.method.id: entry for entry in prepared_a.static_analysis.methods}
                     if prepared_a is not None and prepared_a.static_analysis else {})
        entries_b = ({entry.method.id: entry for entry in prepared_b.static_analysis.methods}
                     if prepared_b is not None and prepared_b.static_analysis else {})
        st.dataframe([
            {"Method A": pair.method_a.signature, "Method B": pair.method_b.signature,
             "Location A": (f"{entries_a[pair.method_a].method.span.start_line}:{entries_a[pair.method_a].method.span.start_column + 1}"
                            if pair.method_a in entries_a else "N/A"),
             "Location B": (f"{entries_b[pair.method_b].method.span.start_line}:{entries_b[pair.method_b].method.span.start_column + 1}"
                            if pair.method_b in entries_b else "N/A"),
             "Token score": pair.matching_score,
             "Admission": pair.admission_reason.value,
             "Fallback eligible": pair.fallback_eligible,
             "CFG": _display_number(pair.semantic_comparison.cfg_similarity.score),
             "Def-use": _display_number(pair.semantic_comparison.def_use_similarity.score),
             "Liveness-aware def-use": _display_number(
                 pair.semantic_comparison.liveness_aware_def_use_similarity.score
                 if pair.semantic_comparison.liveness_aware_def_use_similarity else None),
             "Constant-aware": _display_number(
                 pair.semantic_comparison.constant_aware_expression_similarity.score
                 if pair.semantic_comparison.constant_aware_expression_similarity else None)}
            for pair in static.selected_pairs
        ], hide_index=True, width="stretch")
        metric_names = (
            "cfg_node_similarity", "cfg_edge_similarity", "cfg_similarity", "def_use_similarity",
            "liveness_aware_def_use_similarity", "raw_expression_similarity",
            "constant_aware_expression_similarity",
        )
        for pair in static.selected_pairs:
            with st.expander(f"{pair.method_a.signature} ↔ {pair.method_b.signature} · {pair.admission_reason.value}"):
                st.dataframe([
                     {"Metric": _METRIC_LABELS.get(name, name),
                     "A/B score": (getattr(pair.semantic_comparison, name).score
                                   if getattr(pair.semantic_comparison, name) is not None else None),
                     "Status": (getattr(pair.semantic_comparison, name).status.value
                                if getattr(pair.semantic_comparison, name) is not None else "unavailable"),
                     "Reason": (getattr(pair.semantic_comparison, name).reason
                                if getattr(pair.semantic_comparison, name) is not None else "no evidence")}
                    for name in metric_names
                ], hide_index=True, width="stretch")
        selected = list(static.selected_pairs)
    else:
        st.info("没有选中的方法对。")
    if static.unmatched_a or static.unmatched_b:
        unmatched_rows = []
        for side, identities, prepared in (("A", static.unmatched_a, prepared_a),
                                           ("B", static.unmatched_b, prepared_b)):
            inventory = ({entry.method.id: entry for entry in prepared.static_analysis.methods}
                         if prepared is not None and prepared.static_analysis else {})
            for method_id in identities:
                entry = inventory.get(method_id)
                reasons = [candidate.rejection_reason for candidate in static.candidate_scores
                           if ((side == "A" and candidate.method_a == method_id)
                               or (side == "B" and candidate.method_b == method_id))
                           and candidate.rejection_reason]
                unmatched_rows.append({
                    "Side": side, "Method": method_id.signature,
                    "Inventory status": entry.kind.value if entry else "unavailable",
                    "Diagnostics": "; ".join(entry.diagnostics) if entry else "",
                    "Candidate explanations": "; ".join(dict.fromkeys(reasons)) or "no eligible counterpart",
                })
        st.dataframe(unmatched_rows, hide_index=True, width="stretch")
    if prepared_lookup:
        for side, prepared_file in prepared_lookup:
            st.markdown(f"**{side} 方法清单与排除原因**")
            st.dataframe([
                {"Identity": entry.method.id.signature, "Kind": entry.kind.value,
                 "Token eligible": entry.eligible_for_matching,
                 "Analysis status": entry.semantic.status.value if entry.semantic else "unavailable",
                 "Liveness": entry.semantic.liveness_status.value if entry.semantic else "unavailable",
                 "Constant propagation": entry.semantic.constant_propagation_status.value if entry.semantic else "unavailable",
                 "Constant-aware expressions": entry.semantic.constant_aware_status.value if entry.semantic else "unavailable",
                 "Diagnostics": "; ".join(entry.diagnostics)}
                for entry in prepared_file.methods
            ], hide_index=True, width="stretch")
        choices = []
        for side, prepared_file in prepared_lookup:
            for entry in prepared_file.methods:
                if entry.semantic is not None:
                    choices.append((side, entry))
        if choices:
            selected_index = st.selectbox(
                "Inspect prepared method artifacts", range(len(choices)),
                format_func=lambda index: f"{choices[index][0]} · {choices[index][1].method.id.signature}",
                key="static_method_detail",
            )
            side, entry = choices[selected_index]
            _show_method_evidence(entry, source_a if side == "A" else source_b, side)
    elif selected:
        st.info("Pairwise method feature vectors are available; detailed node facts were not retained by this caller.")


def _fingerprint(*parts) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(repr(part).encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _analysis_config() -> AnalysisConfig:
    with st.sidebar.expander("分析配置与资源限制", expanded=False):
        static_analysis = st.checkbox("启用静态程序分析", value=True, key="static_analysis_enabled")
        matching_mode = st.selectbox(
            "方法匹配模式", ["semantic-assisted", "token-only"], index=0,
            disabled=not static_analysis, key="method_matching_mode",
        )
        matching_threshold = st.slider(
            "方法 Token 匹配阈值", min_value=0.0, max_value=1.0,
            value=0.50, step=0.01, disabled=not static_analysis,
            key="method_matching_threshold",
        )
        normalization = st.selectbox("标识符归一化", [mode.value for mode in IdentifierMode], index=1)
        normalize_literals = st.checkbox("归一化字面量", value=False)
        ngram_size = st.number_input("N-gram 大小", min_value=1, max_value=20, value=3, step=1)
        min_tokens = st.number_input("最小克隆 Token 数", min_value=1, max_value=1000, value=15, step=1)
        with st.expander("高级资源上限", expanded=False):
            max_source_bytes = st.number_input("单文件最大字节数", min_value=1, value=1_048_576, step=1024)
            max_tokens = st.number_input("单文件最大 Token 数", min_value=1, value=5_000, step=100)
            max_batch_files = st.number_input("批量最大文件数", min_value=1, value=50, step=1)
            max_dp_cells = st.number_input("每对最大 DP 单元数", min_value=1, value=4_000_000, step=100_000)
            max_matches = st.number_input("每对最大返回匹配数", min_value=1, value=10_000, step=100)
    return AnalysisConfig(
        normalization=NormalizationConfig(IdentifierMode(normalization), normalize_literals),
        ngram_size=int(ngram_size), min_clone_tokens=int(min_tokens),
        limits=ResourceLimits(int(max_source_bytes), int(max_tokens), int(max_batch_files), int(max_dp_cells), int(max_matches)),
        enable_static_analysis=static_analysis,
        method_matching_mode=(MethodMatchingMode.SEMANTIC_ASSISTED if matching_mode == "semantic-assisted"
                              else MethodMatchingMode.TOKEN_ONLY),
        method_matching_threshold=float(matching_threshold),
    )


def _show_pair_result(result: PairAnalysisResult, source_a: str, source_b: str, label_a: str, label_b: str, key_prefix: str,
                      prepared_a=None, prepared_b=None) -> None:
    st.subheader("分析结果")
    st.caption(f"来源：{label_a}  ↔  {label_b}")
    metrics = [
        ("LCS similarity", result.lcs_similarity),
        ("N-gram cosine", result.ngram_cosine_similarity),
        ("AST node cosine", result.ast_node_cosine_similarity),
        ("AST edge cosine", result.ast_edge_cosine_similarity),
    ]
    columns = st.columns(4)
    for column, (label, value) in zip(columns, metrics):
        column.metric(label, f"{value:.2%}")
    st.bar_chart({"相似度 (%)": {name: value * 100 for name, value in metrics}}, height=220)
    counts = st.columns(4)
    counts[0].metric("Tokens A / B", f"{result.token_count_a} / {result.token_count_b}")
    counts[1].metric("LCS 长度", str(result.lcs_length))
    counts[2].metric("最大连续匹配数", str(len(result.matches)))
    counts[3].metric("覆盖 Token A / B", f"{result.covered_tokens_a} / {result.covered_tokens_b}")
    coverage = st.columns(2)
    coverage[0].metric(f"{label_a} Token coverage", f"{result.coverage_a:.2%}")
    coverage[1].metric(f"{label_b} Token coverage", f"{result.coverage_b:.2%}")

    if not result.matches:
        st.info("没有达到最小长度的连续 Token 匹配。")
    else:
        st.markdown(f"**共 {len(result.matches)} 个最大匹配区域**")
        page_size = 50
        page_count = (len(result.matches) + page_size - 1) // page_size
        page = int(st.number_input("匹配结果页", min_value=1, max_value=page_count, value=1, step=1, key=f"{key_prefix}_page"))
        offset = (page - 1) * page_size
        page_matches = result.matches[offset:offset + page_size]
        st.dataframe([
            {"Match": offset + index + 1, "Tokens": match.matched_tokens,
             f"{label_a} 行": f"{match.region_a.start_line}–{match.region_a.end_line}",
             f"{label_b} 行": f"{match.region_b.start_line}–{match.region_b.end_line}"}
            for index, match in enumerate(page_matches)
        ], hide_index=True, width="stretch")
        choice = st.selectbox(
            "查看匹配区域", options=list(range(len(page_matches))),
            format_func=lambda index: f"Match {offset + index + 1} · {page_matches[index].matched_tokens} tokens",
            key=f"{key_prefix}_match",
        )
        match = page_matches[choice]
        st.markdown("#### 原始匹配片段")
        left, right = st.columns(2)
        left.code(extract_source_fragment(source_a, match.region_a), language="java")
        right.code(extract_source_fragment(source_b, match.region_b), language="java")
        st.markdown("#### 原文件定位（高亮精确 Token 字节范围）")
        left, right = st.columns(2)
        # The helper returns a plain HTML string. Render it through Streamlit's
        # HTML element so it is transported as HTML content rather than parsed
        # as Markdown (which can reinterpret Java punctuation and line breaks).
        left.html(highlighted_source_html(source_a, match.region_a, label_a))
        right.html(highlighted_source_html(source_b, match.region_b, label_b))

    _show_static_analysis(result, source_a, source_b, prepared_a, prepared_b)


def _pairwise_page(config: AnalysisConfig) -> None:
    st.title("Pairwise Analysis")
    st.caption("比较两个 Java 源文件。代码仅解析和分析，不会执行或编译。")
    mode = st.radio("输入方式", ["上传两个文件", "粘贴 Java 源码", "加载示例"], horizontal=True, key="pair_mode")
    source_a = source_b = label_a = label_b = ""
    input_error = None
    inputs_ready = False
    if mode == "上传两个文件":
        first, second = st.columns(2)
        file_a = first.file_uploader("Java 文件 A", type=["java"], key="pair_upload_a")
        file_b = second.file_uploader("Java 文件 B", type=["java"], key="pair_upload_b")
        if file_a and file_b:
            try:
                bytes_a, bytes_b = file_a.getvalue(), file_b.getvalue()
                if len(bytes_a) > config.limits.max_source_bytes or len(bytes_b) > config.limits.max_source_bytes:
                    raise ValueError(f"上传文件超过单文件 {config.limits.max_source_bytes} 字节上限。")
                source_a = bytes_a.decode("utf-8", errors="strict")
                source_b = bytes_b.decode("utf-8", errors="strict")
                label_a, label_b = file_a.name, file_b.name
                inputs_ready = True
            except UnicodeDecodeError:
                input_error = "上传文件必须是有效的 UTF-8 文本。"
            except ValueError as exc:
                input_error = str(exc)
    elif mode == "粘贴 Java 源码":
        first, second = st.columns(2)
        source_a = first.text_area("Java 源码 A", height=280, key="pair_paste_a")
        source_b = second.text_area("Java 源码 B", height=280, key="pair_paste_b")
        label_a, label_b = "粘贴源码 A", "粘贴源码 B"
        inputs_ready = True
    else:
        demo_options = list(_DEMO_PAIRS) + list(_INLINE_DEMOS)
        selection = st.selectbox("示例对", demo_options, key="pair_demo")
        if selection in _DEMO_DESCRIPTIONS:
            st.caption(_DEMO_DESCRIPTIONS[selection])
        if selection in _INLINE_DEMOS:
            source_a, source_b = _INLINE_DEMOS[selection]
            label_a, label_b = f"{selection} · A", f"{selection} · B"
        else:
            path_a, path_b = _DEMO_PAIRS[selection]
            source_a = _read_source(path_a)
            source_b = _read_source(path_b)
            label_a, label_b = str(path_a.relative_to(ROOT)), str(path_b.relative_to(ROOT))
        inputs_ready = True

    if input_error:
        st.error(input_error)
    fingerprint = _fingerprint(mode, label_a, label_b, source_a, source_b, config)
    if st.button("开始分析", type="primary", disabled=not inputs_ready or bool(input_error), key="pair_run"):
        try:
            prepared_a = prepare_java_source(source_a, config)
            prepared_b = prepare_java_source(source_b, config)
            result = compare_prepared_sources(prepared_a, prepared_b)
        except JavaSyntaxError as exc:
            st.session_state.pop("pair_result", None)
            st.error(f"Java 语法错误：{exc}")
        except ResourceLimitError as exc:
            st.session_state.pop("pair_result", None)
            st.error(f"超过资源上限：{exc}")
        except (ValueError, UnicodeError) as exc:
            st.session_state.pop("pair_result", None)
            st.error(f"输入或配置错误：{exc}")
        else:
            st.session_state["pair_result"] = (fingerprint, result, source_a, source_b,
                                                label_a, label_b, prepared_a, prepared_b)

    saved = st.session_state.get("pair_result")
    if saved:
        if saved[0] != fingerprint:
            st.warning("输入或配置已更改；以下旧结果已隐藏。请重新点击“开始分析”。")
        else:
            _, result, source_a_saved, source_b_saved, name_a, name_b, prepared_a, prepared_b = saved
            _show_pair_result(result, source_a_saved, source_b_saved, name_a, name_b,
                              "pair", prepared_a, prepared_b)
            st.download_button(
                "下载 Pairwise JSON",
                data=json.dumps(_pair_payload_v2(result, config) if config.enable_static_analysis
                                else _pair_payload(result), ensure_ascii=False, indent=2, allow_nan=False),
                file_name="codeclone-pairwise-v2.json" if config.enable_static_analysis else "codeclone-pairwise-v1.json",
                mime="application/json",
            )


def _batch_page(config: AnalysisConfig) -> None:
    st.title("Batch Analysis")
    st.caption("递归比较多个 Java 文件。候选筛选可能漏掉局部克隆；默认执行穷举比较。")
    if config.enable_static_analysis and config.method_matching_mode is MethodMatchingMode.SEMANTIC_ASSISTED:
        st.info("语义辅助方法匹配已启用。评估语义发现能力时建议使用穷举模式；筛选掉的文件对没有完整静态分析结果。")
    mode = st.radio("批量输入", ["上传多个文件", "加载示例数据集"], horizontal=True, key="batch_mode")
    sources: dict[str, str] = {}
    input_error = None
    input_labels: tuple[str, ...] = ()
    if mode == "上传多个文件":
        uploads = st.file_uploader("选择多个 .java 文件（不支持 ZIP）", type=["java"], accept_multiple_files=True, key="batch_upload")
        if uploads:
            try:
                sources, input_labels = decode_java_uploads(uploads, config.limits.max_source_bytes)
            except ValueError as exc:
                input_error = str(exc)
        if input_labels:
            st.caption("安全内部文件名顺序：" + "、".join(f"upload_{i:03d}.java ← {name}" for i, name in enumerate(input_labels)))
    else:
        sources = {
            path.relative_to(EXAMPLES).as_posix(): _read_source(path)
            for path in sorted(EXAMPLES.rglob("*.java"))
        }
        input_labels = tuple(sources)
        st.caption(f"已载入 examples/ 中的 {len(sources)} 个 Java 文件。")
    screen = st.checkbox("启用 n-gram 候选筛选", value=False, key="batch_screen")
    threshold = st.slider("筛选阈值", min_value=0.0, max_value=1.0, value=0.30, step=0.01, disabled=not screen, key="batch_threshold")
    sort_by = st.selectbox(
        "分析结果排序",
        ["ngram_cosine_similarity", "lcs_similarity", "ast_node_cosine_similarity", "ast_edge_cosine_similarity", "coverage_a", "coverage_b"],
        key="batch_sort",
    )
    fingerprint = _fingerprint(mode, tuple(sources.items()), input_labels, config, screen, threshold, sort_by)
    if input_error:
        st.error(input_error)
    if st.button("开始批量分析", type="primary", disabled=not sources or bool(input_error), key="batch_run"):
        try:
            if mode == "加载示例数据集":
                result = analyze_directory(EXAMPLES, config, screen=screen, screen_threshold=threshold, sort_by=sort_by)
                stored_sources = {
                    path.relative_to(EXAMPLES).as_posix(): _read_source(path)
                    for path in sorted(EXAMPLES.rglob("*.java"))
                }
            else:
                with tempfile.TemporaryDirectory(prefix="codeclone-upload-") as temp:
                    temp_root = Path(temp)
                    for safe_name, text in sources.items():
                        (temp_root / safe_name).write_bytes(text.encode("utf-8"))
                    result = analyze_directory(temp_root, config, screen=screen, screen_threshold=threshold, sort_by=sort_by)
                stored_sources = dict(sources)
        except (JavaSyntaxError, ResourceLimitError, OSError, ValueError) as exc:
            st.session_state.pop("batch_result", None)
            st.error(f"批量分析失败：{exc}")
        else:
            st.session_state["batch_result"] = (fingerprint, result, stored_sources, input_labels)

    saved = st.session_state.get("batch_result")
    if saved:
        if saved[0] != fingerprint:
            st.warning("输入或配置已更改；以下旧结果已隐藏。请重新点击“开始批量分析”。")
        else:
            _, result, stored_sources, stored_labels = saved
            st.subheader("批量统计")
            stats = st.columns(4)
            stats[0].metric("发现 / 上传文件", str(result.discovered_file_count))
            stats[1].metric("Eligible / Excluded", f"{result.eligible_file_count} / {result.excluded_file_count}")
            stats[2].metric("Eligible unordered pairs", str(result.total_eligible_pairs))
            stats[3].metric("Analyzed / Screened", f"{result.analyzed_pair_count} / {result.screened_out_pair_count}")
            st.caption(
                f"Eligible pairs: {result.total_eligible_pairs} · Fully analyzed: {result.analyzed_pair_count} · "
                f"Screened out: {result.screened_out_pair_count} · Resource limited: {result.resource_limited_pair_count} · "
                f"Failed: {result.failed_pair_count}"
            )
            if result.diagnostics:
                st.markdown("#### 文件诊断")
                st.dataframe([{"文件": d.path, "状态": d.status, "说明": d.message} for d in result.diagnostics], hide_index=True, width="stretch")
            st.markdown("#### 排序后的文件对")
            st.dataframe([
                {
                    "文件 A": pair.path_a,
                    "文件 B": pair.path_b,
                    "状态": pair.status,
                    "N-gram cosine": pair.analysis.ngram_cosine_similarity if pair.analysis else pair.screening_score,
                    "LCS similarity": pair.analysis.lcs_similarity if pair.analysis else None,
                    "匹配数": len(pair.analysis.matches) if pair.analysis else None,
                    "Static status": (pair.analysis.static_analysis.status.value
                                      if pair.analysis and pair.analysis.static_analysis
                                      else "disabled" if pair.status == "analyzed"
                                      else f"unavailable · {pair.status}"),
                    "Method coverage": _display_number(
                        pair.analysis.static_analysis.symmetric_coverage
                        if pair.analysis and pair.analysis.static_analysis else None),
                    "CFG evidence": _display_number(
                        pair.analysis.static_analysis.metrics["cfg_similarity"].file_evidence_score
                        if pair.analysis and pair.analysis.static_analysis else None),
                    "Constant evidence": _display_number(
                        pair.analysis.static_analysis.metrics["constant_aware_expression_similarity"].file_evidence_score
                        if pair.analysis and pair.analysis.static_analysis else None),
                }
                for pair in result.pairs
            ], hide_index=True, width="stretch")
            analyzed = [pair for pair in result.pairs if pair.analysis is not None]
            if analyzed:
                labels = [f"{pair.path_a}  ↔  {pair.path_b}" for pair in analyzed]
                selected = st.selectbox("查看已分析文件对详情", range(len(analyzed)), format_func=lambda index: labels[index], key="batch_pair_select")
                pair = analyzed[selected]
                source_a = stored_sources.get(pair.path_a)
                source_b = stored_sources.get(pair.path_b)
                if source_a is None or source_b is None:
                    st.warning("当前会话中找不到此文件对的源文本，请重新运行批量分析。")
                else:
                    _show_pair_result(pair.analysis, source_a, source_b, pair.path_a, pair.path_b, "batch",
                                      result.prepared_sources.get(pair.path_a),
                                      result.prepared_sources.get(pair.path_b))
            screened_count = result.screened_out_pair_count
            if screened_count:
                st.warning(f"{screened_count} 个文件对被筛选跳过，没有完整语义比较结果。")
            st.download_button(
                "下载 Batch JSON",
                data=json.dumps(_batch_payload_v2(result, config) if config.enable_static_analysis
                                else _batch_payload(result), ensure_ascii=False, indent=2, allow_nan=False),
                file_name="codeclone-batch-v2.json" if config.enable_static_analysis else "codeclone-batch-v1.json",
                mime="application/json",
            )


def _about_page() -> None:
    st.title("About / Algorithms")
    st.markdown("""
### Motivation and analysis

The project demonstrates Java code-clone analysis for a course: lexical token and AST-like metrics are complemented by method-level control-flow and scalar data-flow evidence. It parses source but never compiles or executes it.

- Lexical analysis includes LCS, token n-gram cosine and optional identifier/literal normalization.
- Syntax analysis counts AST-like node and edge roles.
- Local clone detection reports exact contiguous token regions and token coverage.
- Static analysis extracts a supported scalar method IR, builds normal-flow CFGs, and computes reaching definitions, def-use chains, liveness and constant propagation.
- Independent clone features compare CFG structure, dependencies, liveness-aware dependencies and raw or constant-aware return/condition expressions.
- Method matching is either `TOKEN_ONLY` or a conservative `SEMANTIC_ASSISTED` fallback requiring compatible signatures and safe, equal constant-aware return features. File aggregates report matched means and coverage-adjusted evidence separately for each metric.

### Supported subset and limits

The initial scalar analysis covers ordinary intraprocedural `int` and `boolean` locals and parameters, assignments, selected expressions, branches, and basic loops. The CFG models normal control flow. Fields, arrays, calls, heap behavior, exceptions, lambdas, switch/try constructs, interprocedural effects, and complete Java type/definite-assignment semantics are not modeled. Unsupported methods remain available to lexical matching where possible and carry unavailable static-analysis evidence.

Feature vectors can collide, and method matching is a greedy correspondence heuristic. Coverage-adjusted file evidence describes only observed matched pairs; it does not predict missing values. Similarity is not semantic equivalence, a clone verdict, or proof of plagiarism. The application does not issue plagiarism judgments.

Traditional **Type-4** semantic clone detection is not claimed: these independent measurements complement syntax but do not establish equivalent behavior.
""")


def main() -> None:
    st.set_page_config(page_title="CodeClone Analyzer", page_icon="🔎", layout="wide")
    st.markdown("<style>.source-view{font-family:monospace}.source-view pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#111827;color:#e5e7eb;padding:1rem;border-radius:.5rem}.source-view mark{background:#facc15;color:#111827;border-radius:2px}.source-label{font-weight:600;margin:.25rem 0}</style>", unsafe_allow_html=True)
    st.sidebar.title("CodeClone Analyzer")
    page = st.sidebar.radio("功能模块", ["Pairwise Analysis", "Batch Analysis", "About / Algorithms"], key="navigation")
    config = _analysis_config() if page != "About / Algorithms" else None
    if page == "Pairwise Analysis":
        _pairwise_page(config)
    elif page == "Batch Analysis":
        _batch_page(config)
    else:
        _about_page()


if __name__ == "__main__":
    main()
