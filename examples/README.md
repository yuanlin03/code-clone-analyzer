# Demonstration Java files

These small files are reproducible examples for the analysis tools, not a benchmark or evidence of real-world detection accuracy.

- `original/Calculator.java`: baseline arithmetic method.
- `formatting/CalculatorFormatted.java`: same token structure with different whitespace and a comment.
- `renamed/CalculatorRenamed.java`: same implementation with consistently renamed class, method, and local identifiers.
- `literals/CalculatorLiterals.java`: same method structure with changed numeric literals.
- `inserted/CalculatorInserted.java`: baseline method with an inserted logging statement.
- `structural/CalculatorStructural.java`: changed control flow and expression grouping.
- `unrelated/Message.java`: unrelated string-rendering implementation.

Try `python -m codeclone compare examples/original/Calculator.java examples/renamed/CalculatorRenamed.java` or `python -m codeclone batch examples` from the repository root.
