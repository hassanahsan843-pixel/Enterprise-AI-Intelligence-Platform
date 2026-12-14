"""Document type classifier: hashed word features and a one-hidden-layer network, trained
with backpropagation written out by hand (no numerical library is installed).

    features x (sparse, L2-normalised)  ->  h = relu(W1ᵀx + b1)  ->  p = softmax(W2 h + b2)

Inference touches only the rows of W1 for words present, so it is cheap in plain Python.
Training is in `train` below; `python -m app.cli.train_doctype` runs it and writes the model
file that ships with the backend. The pipeline uses it only when the title says nothing and
the model is confident.
"""

import hashlib
import json
import math
import random
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

MODEL_FILE = Path(__file__).with_name("doctype_model.json")
DIM = 4096
_WORD = re.compile(r"[a-z]{2,}")

Sparse = dict[int, float]


def _bucket(token: str) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode(), digest_size=4).digest()) % DIM


def features(title: str, body: str) -> Sparse:
    """Word and word-pair counts, hashed into DIM buckets. The title counts double: it is
    the strongest hint. Numbers and names are left out: they vary, the vocabulary does not."""
    counts: dict[int, float] = {}
    for text, weight in ((title, 2.0), (body[:4000], 1.0)):
        words = _WORD.findall(text.lower())
        for token in [*words, *(f"{a}_{b}" for a, b in zip(words, words[1:], strict=False))]:
            index = _bucket(token)
            counts[index] = counts.get(index, 0.0) + weight
    scaled = {i: 1.0 + math.log(c) for i, c in counts.items()}  # damp repeated words
    norm = math.sqrt(sum(v * v for v in scaled.values())) or 1.0
    return {i: v / norm for i, v in scaled.items()}


@dataclass
class Network:
    classes: list[str]
    hidden: int
    w1: list[list[float]]  # DIM rows of `hidden`
    b1: list[float]
    w2: list[list[float]]  # one row of `hidden` per class
    b2: list[float]
    version: str = "doctype-1"
    metrics: dict[str, object] = field(default_factory=dict)

    @classmethod
    def initial(cls, classes: Sequence[str], hidden: int, seed: int = 7) -> "Network":
        rng = random.Random(seed)  # noqa: S311 - weight initialisation, not secrets
        scale1, scale2 = math.sqrt(2.0 / 64), math.sqrt(2.0 / hidden)  # He-style, ~64 active inputs
        return cls(
            classes=list(classes),
            hidden=hidden,
            w1=[[rng.gauss(0, scale1) for _ in range(hidden)] for _ in range(DIM)],
            b1=[0.0] * hidden,
            w2=[[rng.gauss(0, scale2) for _ in range(hidden)] for _ in classes],
            b2=[0.0] * len(classes),
        )

    # --- forward ----------------------------------------------------------------------
    def _forward(self, x: Sparse) -> tuple[list[float], list[float], list[float]]:
        pre = list(self.b1)
        for index, value in x.items():
            row = self.w1[index]
            for j in range(self.hidden):
                pre[j] += row[j] * value
        hidden = [v if v > 0 else 0.0 for v in pre]
        logits = [math.sumprod(row, hidden) + b for row, b in zip(self.w2, self.b2, strict=True)]
        top = max(logits)
        exps = [math.exp(v - top) for v in logits]
        total = sum(exps)
        return pre, hidden, [e / total for e in exps]

    def probabilities(self, x: Sparse) -> list[float]:
        return self._forward(x)[2]

    def predict(self, title: str, body: str) -> tuple[str, float]:
        probs = self.probabilities(features(title, body))
        best = max(range(len(probs)), key=probs.__getitem__)
        return self.classes[best], probs[best]

    # --- backward ---------------------------------------------------------------------
    def loss(self, x: Sparse, label: int, l2: float = 0.0) -> float:
        """Cross-entropy of one example (plus L2 on the weights it touches)."""
        probs = self.probabilities(x)
        penalty = sum(w * w for row in self.w2 for w in row)
        penalty += sum(w * w for i in x for w in self.w1[i])
        return -math.log(max(probs[label], 1e-12)) + 0.5 * l2 * penalty

    def gradients(
        self, x: Sparse, label: int, l2: float = 0.0
    ) -> tuple[dict[int, list[float]], list[float], list[list[float]], list[float]]:
        """d loss / d parameters for one example, by the chain rule:

        dL/dlogit_k = p_k - [k == label]                     (softmax + cross-entropy)
        dL/dW2[k][j] = dlogit_k * h_j        dL/db2[k] = dlogit_k
        dL/dh_j = Σ_k dlogit_k * W2[k][j]
        dL/dpre_j = dL/dh_j * [pre_j > 0]                    (ReLU)
        dL/dW1[i][j] = x_i * dpre_j          dL/db1[j] = dpre_j
        """
        pre, hidden, probs = self._forward(x)
        dlogit = [p - (1.0 if k == label else 0.0) for k, p in enumerate(probs)]
        g_w2 = [
            [d * h + l2 * w for h, w in zip(hidden, row, strict=True)]
            for d, row in zip(dlogit, self.w2, strict=True)
        ]
        g_b2 = dlogit
        dhidden = [
            sum(dlogit[k] * self.w2[k][j] for k in range(len(dlogit))) for j in range(self.hidden)
        ]
        dpre = [g if p > 0 else 0.0 for g, p in zip(dhidden, pre, strict=True)]
        g_w1 = {
            i: [v * d + l2 * w for d, w in zip(dpre, self.w1[i], strict=True)] for i, v in x.items()
        }
        return g_w1, dpre, g_w2, g_b2

    def step(self, x: Sparse, label: int, rate: float, l2: float) -> None:
        g_w1, g_b1, g_w2, g_b2 = self.gradients(x, label, l2)
        for i, grad in g_w1.items():
            row = self.w1[i]
            for j in range(self.hidden):
                row[j] -= rate * grad[j]
        for j in range(self.hidden):
            self.b1[j] -= rate * g_b1[j]
        for k, grad in enumerate(g_w2):
            row = self.w2[k]
            for j in range(self.hidden):
                row[j] -= rate * grad[j]
            self.b2[k] -= rate * g_b2[k]

    # --- storage ----------------------------------------------------------------------
    def save(self, path: Path = MODEL_FILE) -> None:
        # Only rows that training touched are stored; the rest are their random start and
        # can be zero, since no training word maps there.
        rows = {
            str(i): [round(w, 5) for w in row]
            for i, row in enumerate(self.w1)
            if any(abs(w) > 1e-9 for w in row)
        }
        path.write_text(
            json.dumps(
                {
                    "version": self.version,
                    "classes": self.classes,
                    "hidden": self.hidden,
                    "w1": rows,
                    "b1": [round(v, 5) for v in self.b1],
                    "w2": [[round(w, 5) for w in row] for row in self.w2],
                    "b2": [round(v, 5) for v in self.b2],
                    "metrics": self.metrics,
                },
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )

    _trained: set[int] = field(default_factory=set)

    @classmethod
    def load(cls, path: Path = MODEL_FILE) -> "Network":
        data = json.loads(path.read_text(encoding="utf-8"))
        hidden = data["hidden"]
        w1 = [[0.0] * hidden for _ in range(DIM)]
        for index, row in data["w1"].items():
            w1[int(index)] = row
        return cls(
            data["classes"], hidden, w1, data["b1"], data["w2"], data["b2"],
            data["version"], data.get("metrics", {}),
        )  # fmt: skip


def train(
    examples: Sequence[tuple[Sparse, int]],
    validation: Sequence[tuple[Sparse, int]],
    classes: Sequence[str],
    hidden: int = 16,
    epochs: int = 12,
    rate: float = 0.08,
    l2: float = 1e-5,
    seed: int = 7,
) -> Network:
    """Plain SGD, one example at a time, rate halved when validation accuracy stops
    improving; the best epoch on validation is kept."""
    network = Network.initial(classes, hidden, seed)
    network._trained = {i for x, _ in examples for i in x}
    rng = random.Random(seed)  # noqa: S311 - shuffling, not secrets
    order = list(examples)
    best, kept = -1.0, None
    for epoch in range(epochs):
        rng.shuffle(order)
        for x, label in order:
            network.step(x, label, rate, l2)
        score = accuracy(network, validation)
        print(f"epoch {epoch + 1}: validation accuracy {score:.3f} (rate {rate:.3f})", flush=True)
        if score > best:
            best = score
            kept = json.dumps([network.w1, network.b1, network.w2, network.b2])
        else:
            rate /= 2
    if kept is not None:
        network.w1, network.b1, network.w2, network.b2 = json.loads(kept)
    # Words never seen in training keep their random start; zero them, so the model that is
    # evaluated and the one saved (trained rows only) behave the same.
    for index in range(DIM):
        if index not in network._trained:
            network.w1[index] = [0.0] * hidden
    return network


def accuracy(network: Network, examples: Sequence[tuple[Sparse, int]]) -> float:
    if not examples:
        return 0.0
    right = 0
    for x, label in examples:
        probs = network.probabilities(x)
        right += max(range(len(probs)), key=probs.__getitem__) == label
    return right / len(examples)


_LOADED: Network | None = None


def classify(title: str, body: str, threshold: float = 0.7) -> str | None:
    """The document type when the model is confident, else None. No model file: None."""
    global _LOADED
    if _LOADED is None:
        if not MODEL_FILE.exists():
            return None
        _LOADED = Network.load()
    label, probability = _LOADED.predict(title, body)
    return label if probability >= threshold else None
