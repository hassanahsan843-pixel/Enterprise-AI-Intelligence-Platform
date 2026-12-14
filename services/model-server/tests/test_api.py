from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.models import cached_revision


class FakeBackend:
    def embed(self, model: str, texts: list[str]) -> tuple[list[list[float]], str]:
        return [[1.0, 0.0] for _ in texts], f"{model}@fake"

    def rerank(self, model: str, query: str, passages: list[str]) -> list[float]:
        return [float(len(p)) for p in passages]

    def count_tokens(self, model: str, texts: list[str]) -> list[int]:
        return [len(t.split()) + 2 for t in texts]


client = TestClient(create_app(FakeBackend()))


def test_embed() -> None:
    body = client.post("/embed", json={"texts": ["a", "b"]}).json()
    assert body["dim"] == 2
    assert len(body["vectors"]) == 2


def test_rerank() -> None:
    response = client.post("/rerank", json={"query": "q", "passages": ["a", "abc"]})
    assert response.json() == {"scores": [1.0, 3.0]}


def test_unknown_model_is_rejected() -> None:
    response = client.post("/embed", json={"model": "someone/else", "texts": ["a"]})
    assert response.status_code == 400


def test_empty_and_oversized_batches_are_rejected() -> None:
    assert client.post("/embed", json={"texts": []}).status_code == 422
    assert client.post("/embed", json={"texts": ["a"] * 65}).status_code == 422


def test_cached_revision(tmp_path: Path) -> None:
    assert cached_revision("org/name", tmp_path) == "unknown"
    ref = tmp_path / "models--org--name" / "refs" / "main"
    ref.parent.mkdir(parents=True)
    ref.write_text("abc123\n")
    assert cached_revision("org/name", tmp_path) == "abc123"


def test_tokenize() -> None:
    assert client.post("/tokenize", json={"texts": ["a b c", "d"]}).json() == {"counts": [5, 3]}
    assert client.post("/tokenize", json={"model": "x/y", "texts": ["a"]}).status_code == 400
