"""Standard-library statistics for evaluation_v1; missing evidence stays missing."""
from math import sqrt
from statistics import mean, median


def describe(values):
    values = [float(v) for v in values if v is not None]
    if not values:
        return {"count": 0, "mean": None, "median": None, "stddev_population": None}
    avg = mean(values)
    return {"count": len(values), "mean": avg, "median": median(values),
            "stddev_population": sqrt(sum((x - avg) ** 2 for x in values) / len(values))}


def paired_deltas(rows, left_key, right_key):
    pairs = [(r["pair_id"], r[left_key], r[right_key]) for r in rows
             if r.get(left_key) is not None and r.get(right_key) is not None]
    return {"pair_ids": [x[0] for x in pairs], "deltas": [x[2] - x[1] for x in pairs],
            "left": [x[1] for x in pairs], "right": [x[2] for x in pairs]}


def roc_auc(labels, scores):
    pairs = [(bool(y), float(s)) for y, s in zip(labels, scores) if s is not None]
    pos = [s for y, s in pairs if y]
    neg = [s for y, s in pairs if not y]
    if not pos or not neg:
        return None
    return sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in pos for n in neg) / (len(pos) * len(neg))


def classification(labels, scores, threshold=0.5):
    tp = fp = tn = fn = unavailable = 0
    for label, score in zip(labels, scores):
        if score is None:
            unavailable += 1
        elif label and score >= threshold:
            tp += 1
        elif label:
            fn += 1
        elif score >= threshold:
            fp += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "precision": precision,
            "recall": recall, "f1": f1, "unavailable": unavailable}


def common_subset(rows, key_a, key_b):
    common = [r for r in rows if r.get(key_a) is not None and r.get(key_b) is not None]
    return {"pair_ids": [r["pair_id"] for r in common],
            "a": [r[key_a] for r in common], "b": [r[key_b] for r in common]}


def runtime_ratio(numerator, denominator):
    return numerator / denominator if denominator else None
