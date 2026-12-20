# Report materials v1

Materials are generated only from the frozen results in benchmarks/evaluation_v1/results/formal_20261214T081914Z. The generator does not run analysis or timing experiments.

Reproduce from repository root:

    .venv/bin/python benchmarks/report_materials_v1/generate_report_materials.py
    .venv/bin/python benchmarks/report_materials_v1/validate_report_materials.py

Only Python standard library facilities are used. Matplotlib, NumPy, pandas, and Pillow were unavailable, so figures are SVG only; PNG/PDF were not generated. Exact plotted data and source-result provenance are included as CSV in figure_data.

Contents: figures (eight core and supplementary panels), figure_data, Markdown/LaTeX tables, findings, limitations, actual representative source copies, and validation artifacts. Behavioral labels are controlled constructed relationships, not universal clone labels. Similarity does not establish equivalence, plagiarism, authorship, or intent.
