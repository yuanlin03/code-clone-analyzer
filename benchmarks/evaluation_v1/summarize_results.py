#!/usr/bin/env python3
"""Print concise counts from result artifacts; does not recalculate scores."""
import json
import sys
from pathlib import Path

if len(sys.argv) != 2: raise SystemExit("usage: summarize_results.py RESULT_DIRECTORY")
p=Path(sys.argv[1])
metadata=json.loads((p/"run_metadata.json").read_text())
pairs=[json.loads(line) for line in (p/"pair_results.jsonl").read_text().splitlines()]
print(json.dumps({"run_kind":metadata["run_kind"],"pairs":len(pairs),
                  "statuses":{status:sum(r["status"]==status for r in pairs) for status in sorted({r["status"] for r in pairs})},
                  "failures":len(json.loads((p/"failures.json").read_text())),"result_directory":str(p)},indent=2))
