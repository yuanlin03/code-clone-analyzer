import json
import math
import unittest

from stats import classification, common_subset, describe, paired_deltas, roc_auc, runtime_ratio
from run_evaluation import summarize


class StatisticsTests(unittest.TestCase):
    def test_missing_is_not_zero_and_stddev_is_population(self):
        result = describe([1, None, 3])
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["mean"], 2)
        self.assertEqual(result["median"], 2)
        self.assertEqual(result["stddev_population"], 1)
        self.assertIsNone(describe([None])["mean"])

    def test_paired_deltas_share_available_ids(self):
        rows = [{"pair_id":"a","x":0.2,"y":0.5}, {"pair_id":"b","x":None,"y":0.9}, {"pair_id":"c","x":0.1,"y":0.2}]
        result = paired_deltas(rows,"x","y")
        self.assertEqual(result["pair_ids"],["a","c"])
        self.assertEqual(result["deltas"],[0.3,0.1])

    def test_auc_ties_and_missing_class(self):
        self.assertEqual(roc_auc([True,True,False,False],[0.9,0.5,0.5,0.1]),0.875)
        self.assertIsNone(roc_auc([True,True],[0.2,0.7]))

    def test_zero_denominators(self):
        result=classification([False,False],[0.1,None])
        self.assertEqual((result["tp"],result["fp"],result["tn"],result["fn"]),(0,0,1,0))
        self.assertEqual((result["precision"],result["recall"],result["f1"]),(0,0,0))
        self.assertEqual(result["unavailable"],1)

    def test_common_subset_uses_only_identical_rows(self):
        result=common_subset([{"pair_id":"a","x":0.1,"y":0.2},{"pair_id":"b","x":None,"y":0.8}],"x","y")
        self.assertEqual(result["pair_ids"],["a"])

    def test_runtime_ratio_comparable(self):
        self.assertEqual(runtime_ratio(300,100),3)
        self.assertIsNone(runtime_ratio(300,0))

    def test_category_denominators_and_common_population(self):
        rows=[]
        for pair_id,relationship,score in (("p1","equivalent_by_construction",0.8),("p2","behaviorally_different",0.2)):
            rows.append({"pair_id":pair_id,"category":"C01","behavioral_relationship":relationship,
                         "legacy":{"token_lcs_similarity":score},"level_a":{"metrics":{"cfg_similarity":score}}})
        categories,_,discrimination,_,_,common=summarize(rows,[])
        self.assertEqual(categories[0]["pair_count"],2)
        self.assertEqual(categories[0]["lcs_similarity_available"],2)
        token_cfg=next(x for x in common if x["feature_a"]=="lcs_similarity" and x["feature_b"]=="cfg_similarity")
        self.assertEqual(token_cfg["common_count"],2)
        self.assertEqual(token_cfg["common_pair_ids"],["p1","p2"])
        token_auc=next(x for x in discrimination if x["metric"]=="lcs_similarity")
        self.assertEqual((token_auc["available_positive"],token_auc["available_negative"]),(1,1))

    def test_output_serialization_refuses_nonfinite(self):
        with self.assertRaises(ValueError):
            json.dumps({"score":math.nan},allow_nan=False)


if __name__ == "__main__":
    unittest.main()
