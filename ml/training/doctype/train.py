"""Train the document type classifier and compare it with the title rules.

    docker run --rm -v "<repo>/backend:/w" -v "<repo>/ml:/ml" -e PYTHONPATH=/w -w /w \\
        eap-backend-tools:dev python /ml/training/doctype/train.py

Reads ml/datasets/doctype (run generate.py first), trains on `train`, picks the epoch on
`val`, and reports on `test` (a writing style unseen in training). Writes the model next to
its code (backend/app/ml/doctype_model.json) and the report to ml/experiments/doctype.json.
"""

import json
import sys
import time
from collections import Counter
from pathlib import Path

from app.ingestion.text import guess_document_type
from app.ml import doctype

DATA = Path(sys.argv[1] if len(sys.argv) > 1 else "/ml/datasets/doctype")
REPORT = DATA.parents[1] / "experiments" / "doctype.json"


def load(name: str) -> list[dict[str, str]]:
    return [json.loads(line) for line in (DATA / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]


def scores(truth: list[str], guessed: list[str | None], classes: list[str]) -> dict[str, object]:
    """Accuracy, macro F1 and, for each class, precision and recall. None counts as wrong."""
    per_class = {}
    for name in classes:
        tp = sum(t == name and g == name for t, g in zip(truth, guessed, strict=True))
        fp = sum(t != name and g == name for t, g in zip(truth, guessed, strict=True))
        fn = sum(t == name and g != name for t, g in zip(truth, guessed, strict=True))
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[name] = {"precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3)}
    answered = [(t, g) for t, g in zip(truth, guessed, strict=True) if g is not None]
    return {
        "accuracy": round(sum(t == g for t, g in zip(truth, guessed, strict=True)) / len(truth), 3),
        "precision_when_answered": round(sum(t == g for t, g in answered) / len(answered), 3) if answered else None,
        "macro_f1": round(sum(c["f1"] for c in per_class.values()) / len(classes), 3),
        "answered": round(sum(g is not None for g in guessed) / len(guessed), 3),
        "per_class": per_class,
    }


def main() -> None:
    train, val, seen, test = load("train"), load("val"), load("test_seen"), load("test")
    classes = sorted({r["label"] for r in train})
    index = {name: i for i, name in enumerate(classes)}

    def encode(rows: list[dict[str, str]]) -> list[tuple[doctype.Sparse, int]]:
        return [(doctype.features(r["title"], r["body"]), index[r["label"]]) for r in rows]

    started = time.monotonic()
    network = doctype.train(encode(train), encode(val), classes)
    took = time.monotonic() - started

    def evaluate(rows: list[dict[str, str]]) -> dict[str, object]:
        truth = [r["label"] for r in rows]
        model: list[str | None] = []
        confident: list[str | None] = []
        for row in rows:
            label, probability = network.predict(row["title"], row["body"])
            model.append(label)
            confident.append(label if probability >= 0.7 else None)
        rules = [guess_document_type(r["title"], r["title"]) for r in rows]
        combined = [rule or guess for rule, guess in zip(rules, confident, strict=True)]
        return {
            "title_rules": scores(truth, rules, classes),
            "model": scores(truth, model, classes),
            "model_confident_0.7": scores(truth, confident, classes),
            "rules_then_confident_model (as deployed)": scores(truth, combined, classes),
            "confusions": Counter(
                f"{t}->{g}" for t, g in zip(truth, model, strict=True) if t != g
            ).most_common(6),
        }

    report = {
        "data": {"train": len(train), "val": len(val), "test_seen": len(seen), "test": len(test),
                 "test_note": "test: writing style (family 2) never seen in training"},
        "training_seconds": round(took, 1),
        "validation_accuracy": round(doctype.accuracy(network, encode(val)), 3),
        "test_seen": evaluate(seen),
        "test": evaluate(test),
    }  # fmt: skip
    network.metrics = {"test_accuracy": report["test"]["model"]["accuracy"]}  # type: ignore[index]
    network.save()
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"validation accuracy {report['validation_accuracy']}, trained in {took:.0f} s")
    for split in ("test_seen", "test"):
        print(f"\n{split}:")
        for name, result in report[split].items():  # type: ignore[union-attr]
            if name == "confusions":
                print("  most confused:", result)
                continue
            precision = result["precision_when_answered"]
            print(f"  {name:42} accuracy {result['accuracy']:.3f}  macro F1 {result['macro_f1']:.3f}"
                  f"  answered {result['answered']:.0%}  right when answered {precision}")


if __name__ == "__main__":
    main()
