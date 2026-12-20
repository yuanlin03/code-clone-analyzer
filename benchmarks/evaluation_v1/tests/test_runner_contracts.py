import unittest
from pathlib import Path
import sys
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run_evaluation import classify_failure, method_name
from codeclone.parser import JavaSyntaxError
from codeclone.resources import ResourceLimitError
from codeclone.semantic_features import EvidenceStatus


class RunnerContractTests(unittest.TestCase):
    def test_failure_kinds_remain_distinct(self):
        self.assertEqual(classify_failure(JavaSyntaxError("invalid Java syntax")),"invalid_input")
        self.assertEqual(classify_failure(ResourceLimitError("resource limit")),"resource_limit")
        self.assertEqual(classify_failure(RuntimeError("unsupported")),"analysis_failure")

    def test_identity_uses_declared_signature_name(self):
        class M:
            class Id:
                signature="calculate(int)->int"
            id=Id()
        self.assertEqual(method_name(M()),"calculate")

    def test_invalid_and_unsupported_are_distinct(self):
        invalid=classify_failure(JavaSyntaxError("invalid Java syntax"))
        unsupported=EvidenceStatus.UNSUPPORTED.value
        self.assertNotEqual(invalid,unsupported)
        self.assertEqual(invalid,"invalid_input")

    def test_runner_requires_explicit_mode(self):
        runner=Path(__file__).resolve().parents[1]/"run_evaluation.py"
        result=subprocess.run([sys.executable,str(runner)],capture_output=True,text=True)
        self.assertEqual(result.returncode,2)
        self.assertIn("--smoke",result.stderr)
        self.assertIn("--formal",result.stderr)


if __name__ == "__main__": unittest.main()
