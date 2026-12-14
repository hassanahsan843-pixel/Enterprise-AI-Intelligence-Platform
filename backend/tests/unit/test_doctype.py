"""The document type classifier: hand-written backpropagation checked against numerical
derivatives, training on a small problem, and the shipped model's behaviour."""

import random

import pytest

from app.ml import doctype


def _example(seed: int) -> tuple[doctype.Sparse, int]:
    rng = random.Random(seed)  # noqa: S311 - test data, not secrets
    return {rng.randrange(doctype.DIM): rng.uniform(0.1, 1.0) for _ in range(6)}, rng.randrange(3)


@pytest.mark.parametrize("l2", [0.0, 1e-2])
def test_backpropagation_matches_numerical_gradients(l2: float) -> None:
    network = doctype.Network.initial(["a", "b", "c"], hidden=5, seed=3)
    x, label = _example(11)
    g_w1, g_b1, g_w2, g_b2 = network.gradients(x, label, l2)
    step = 1e-6

    def numeric(get: list[float], j: int) -> float:
        original = get[j]
        get[j] = original + step
        up = network.loss(x, label, l2)
        get[j] = original - step
        down = network.loss(x, label, l2)
        get[j] = original
        return (up - down) / (2 * step)

    # The bias of the first layer carries no L2 term in `loss` or in `gradients`.
    checks = [(network.w2[k], g_w2[k]) for k in range(3)] + [(network.b2, g_b2)]
    checks += [(network.w1[i], g_w1[i]) for i in x]
    if l2 == 0:
        checks.append((network.b1, g_b1))
    for weights, grads in checks:
        for j in range(len(weights)):
            assert grads[j] == pytest.approx(numeric(weights, j), rel=1e-4, abs=1e-7)


def test_training_learns_a_separable_problem() -> None:
    words = {"alpha": 0, "beta": 1, "gamma": 2}
    rows = [
        (doctype.features("", f"{word} {word} filler {n}"), label)
        for n in range(30)
        for word, label in words.items()
    ]
    network = doctype.train(rows, rows, list(words), hidden=6, epochs=8)
    assert doctype.accuracy(network, rows) == 1.0


def test_features_are_normalised_and_weight_the_title() -> None:
    x = doctype.features("Invoice", "amount due")
    assert sum(v * v for v in x.values()) == pytest.approx(1.0)
    assert x[doctype._bucket("invoice")] > x[doctype._bucket("amount")]
    assert doctype.features("", "") == {}


def test_the_shipped_model_answers_only_when_confident() -> None:
    assert doctype.MODEL_FILE.exists()
    payslip = (
        "Employee ID 4411. Pay period: 2026-03-01 to 2026-03-31. Gross pay: 5,000.00 USD. "
        "Income tax withheld: 700.00 USD. Deductions: pension and health insurance. Net pay."
    )
    assert doctype.classify("Scan 0042", payslip) == "payroll"
    assert doctype.classify("Untitled", "zebra quantum marmalade") is None
