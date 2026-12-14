import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from codeclone.analysis import AnalysisConfig, analyze_java_sources
from codeclone.cli import _pair_payload, _pair_payload_v2


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"


def widget(items, label):
    return next(item for item in items if item.label == label)


def test_app_starts_and_renders_pairwise_defaults():
    app = AppTest.from_file(str(APP)).run()
    assert not app.exception
    assert any(item.value == "Pairwise Analysis" for item in app.radio)
    assert any(item.label == "输入方式" for item in app.radio)
    assert any(item.label == "开始分析" and item.disabled for item in app.button)


def test_pairwise_demo_displays_real_metrics_and_match_selection():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("加载示例").run()
    widget(app.button, "开始分析").click().run()
    assert not app.exception
    metric_values = {metric.label: metric.value for metric in app.metric}
    assert metric_values["LCS similarity"] == "100.00%"
    assert metric_values["N-gram cosine"] == "100.00%"
    assert metric_values["AST node cosine"] == "100.00%"
    assert metric_values["AST edge cosine"] == "100.00%"
    assert metric_values["最大连续匹配数"] == "1"
    select = widget(app.selectbox, "查看匹配区域")
    select.set_value(0).run()
    assert not app.exception
    rendered_html = [item.value for item in app.html]
    assert any('class="source-view"' in value and "<mark>" in value for value in rendered_html)
    assert all("&lt;script" not in value or "<script" not in value for value in rendered_html)
    assert not any("[object Object]" in value for value in rendered_html)


def test_configuration_change_hides_stale_pair_result():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("加载示例").run()
    widget(app.button, "开始分析").click().run()
    widget(app.selectbox, "标识符归一化").set_value("raw").run()
    assert any("旧结果已隐藏" in item.value for item in app.warning)


def test_invalid_source_and_resource_limit_are_clear_ui_messages():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("粘贴 Java 源码").run()
    textareas = {item.label: item for item in app.text_area}
    textareas["Java 源码 A"].set_value("class Broken {")
    textareas["Java 源码 B"].set_value("class B {}").run()
    widget(app.button, "开始分析").click().run()
    assert any("Java 语法错误" in item.value for item in app.error)
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("加载示例").run()
    max_bytes = widget(app.number_input, "单文件最大字节数")
    max_bytes.set_value(2).run()
    widget(app.button, "开始分析").click().run()
    assert any("超过资源上限" in item.value for item in app.error)


def test_batch_demo_accounting_selection_and_navigation():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "功能模块").set_value("Batch Analysis").run()
    widget(app.radio, "批量输入").set_value("加载示例数据集").run()
    widget(app.button, "开始批量分析").click().run()
    assert not app.exception
    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics["发现 / 上传文件"] == "7"
    assert metrics["Eligible unordered pairs"] == "21"
    assert "Fully analyzed: 21" in " ".join(item.value for item in app.caption)
    assert widget(app.selectbox, "查看已分析文件对详情")
    widget(app.radio, "功能模块").set_value("About / Algorithms").run()
    assert not app.exception
    assert any("Type-4" in item.value for item in app.markdown)


def test_ui_pair_json_export_values_are_numeric_and_schema_versioned():
    a = "class A { int f(){return 1;} }"
    result = analyze_java_sources(a, a, AnalysisConfig(min_clone_tokens=3))
    payload = _pair_payload(result)
    encoded = json.dumps(payload, allow_nan=False)
    decoded = json.loads(encoded)
    assert decoded["schema_version"] == 1
    assert isinstance(decoded["lcs_similarity"], float)
    assert decoded["lcs_similarity"] == 1.0
    static_config = AnalysisConfig(min_clone_tokens=3, enable_static_analysis=True)
    static_result = analyze_java_sources(a, a, static_config)
    version_two = json.loads(json.dumps(_pair_payload_v2(static_result, static_config), allow_nan=False))
    assert version_two["schema_version"] == 2
    assert version_two["static_analysis"]["status"] == "available"
    assert "source" not in version_two


def test_static_analysis_defaults_on_and_exposes_matching_modes():
    app = AppTest.from_file(str(APP)).run()
    assert widget(app.checkbox, "启用静态程序分析").value is True
    mode = widget(app.selectbox, "方法匹配模式")
    assert mode.value == "semantic-assisted"
    assert widget(app.slider, "方法 Token 匹配阈值").value == 0.50
    mode.set_value("token-only").run()
    assert not app.exception


def test_token_only_ui_mode_keeps_constant_rewrite_below_gate():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("加载示例").run()
    widget(app.selectbox, "示例对").set_value("Constant expression rewrite · 6 should match 2*3").run()
    widget(app.selectbox, "方法匹配模式").set_value("token-only").run()
    widget(app.button, "开始分析").click().run()
    assert not app.exception
    assert any("没有选中的方法对" in item.value for item in app.info)


def test_constant_rewrite_example_renders_fallback_and_static_metric_panels():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("加载示例").run()
    widget(app.selectbox, "示例对").set_value("Constant expression rewrite · 6 should match 2*3").run()
    widget(app.button, "开始分析").click().run()
    assert not app.exception
    assert any("Static Program Analysis" in item.value for item in app.header)
    tables = [item.value for item in app.dataframe]
    rendered = " ".join(" ".join(str(cell) for cell in value.to_numpy().flatten())
                        for value in tables)
    assert "Constant-aware expression similarity" in rendered
    pair_table = next(value for value in tables if "Admission" in value.columns)
    assert pair_table.iloc[0]["Admission"] == "constant_aware_fallback"
    # The selected pair table retains the real token score rather than substituting fallback evidence.
    assert pair_table.iloc[0]["Token score"] == pytest.approx(0.1025978352)


def test_static_analysis_can_be_disabled_and_stale_results_are_hidden():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("加载示例").run()
    widget(app.checkbox, "启用静态程序分析").set_value(False).run()
    widget(app.button, "开始分析").click().run()
    assert any("静态程序分析已关闭" in item.value for item in app.info)
    widget(app.checkbox, "启用静态程序分析").set_value(True).run()
    assert any("旧结果已隐藏" in item.value for item in app.warning)


def test_throwing_insertion_and_unsupported_method_are_explained_in_detail():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("加载示例").run()
    widget(app.selectbox, "示例对").set_value("Potentially throwing insertion").run()
    widget(app.button, "开始分析").click().run()
    assert not app.exception
    markdown = " ".join(item.value for item in app.markdown)
    assert "Feature-only filtering decisions" in markdown
    method_picker = widget(app.selectbox, "Inspect prepared method artifacts")
    method_picker.set_value(1).run()
    assert any("may_throw" in str(cell)
               for table in app.dataframe for cell in table.value.to_numpy().flatten())
    filter_table = next(table.value for table in app.dataframe if "Filtered" in table.value.columns)
    assert not any(filter_table["Filtered"])
    assert any("may_throw" in str(reason) for reason in filter_table["Reason"])
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("加载示例").run()
    widget(app.selectbox, "示例对").set_value("Unsupported field access").run()
    widget(app.button, "开始分析").click().run()
    assert not app.exception
    assert any("unsupported_concrete" in str(cell)
               for table in app.dataframe for cell in table.value.to_numpy().flatten())


def test_pure_dead_insertion_shows_filtering_and_original_metric_difference():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "输入方式").set_value("加载示例").run()
    widget(app.selectbox, "示例对").set_value("Pure dead-value insertion").run()
    widget(app.button, "开始分析").click().run()
    assert not app.exception
    selected = next(table.value for table in app.dataframe if "Liveness-aware def-use" in table.value.columns)
    row = selected.iloc[0]
    assert row["Def-use"] == pytest.approx(0.8164965809)
    assert row["Liveness-aware def-use"] == pytest.approx(1.0)
    picker = widget(app.selectbox, "Inspect prepared method artifacts")
    picker.set_value(1).run()
    filter_table = next(table.value for table in app.dataframe if "Filtered" in table.value.columns)
    assert any(filter_table["Filtered"])
    assert any("supported scalar expression" in str(reason) for reason in filter_table["Reason"])


def test_batch_static_results_retain_prepared_method_artifacts_for_detail_views():
    app = AppTest.from_file(str(APP)).run()
    widget(app.radio, "功能模块").set_value("Batch Analysis").run()
    widget(app.radio, "批量输入").set_value("加载示例数据集").run()
    widget(app.button, "开始批量分析").click().run()
    assert not app.exception
    assert any("Static status" in item.value.columns for item in app.dataframe)
    assert any("Static Program Analysis" in item.value for item in app.header)
    assert any("Inspect prepared method artifacts" == item.label for item in app.selectbox)
