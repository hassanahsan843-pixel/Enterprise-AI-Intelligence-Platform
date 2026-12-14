"""The parser service and the clients of services that live elsewhere (parser, reranker,
breached-password lookup, mail), without the real servers."""

import json
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from app.ai.retrieval.rerank import HttpReranker, reranker_for
from app.core.config import Settings
from app.ingestion import parser_service, sandbox
from app.ingestion.errors import PermanentError, Rejected
from app.security import passwords
from app.services import mail

# Captured before any test replaces httpx.AsyncClient (every module shares the same httpx).
REAL_CLIENT = httpx.AsyncClient

# --- the parser service ------------------------------------------------------------------


def test_parser_service_parses_and_refuses() -> None:
    client = TestClient(parser_service.app)
    assert client.get("/healthz").json() == {"status": "ok"}
    ok = client.post("/parse?kind=txt", content=b"Leave is 25 days.\n\nCarry-over is 5 days.")
    assert ok.status_code == 200 and ok.json()["page_count"] == 1
    assert client.post("/parse?kind=exe", content=b"MZ").status_code == 400
    assert client.post("/parse?kind=txt&languages=eng;rm", content=b"x").status_code == 400
    corrupt = client.post("/parse?kind=pdf", content=b"%PDF-1.4 not really")
    assert corrupt.status_code == 422 and corrupt.json() == {
        "error": "corrupt_file",
        "rejected": True,
    }


def test_parser_service_limits_the_body(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parser_service, "MAX_BYTES", 10)
    response = TestClient(parser_service.app).post("/parse?kind=txt", content=b"x" * 11)
    assert response.status_code == 413


def test_parser_service_reports_permanent_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(*_: Any) -> dict[str, Any]:
        raise PermanentError("parser_timeout")

    monkeypatch.setattr(parser_service, "run_parser", fail)
    response = TestClient(parser_service.app).post("/parse?kind=txt", content=b"x")
    assert response.status_code == 422
    assert response.json() == {"error": "parser_timeout", "rejected": False}


# --- the worker's client for it ----------------------------------------------------------


def _answer(status: int, body: Any) -> Any:
    real = REAL_CLIENT

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/parse"
            assert request.url.params["kind"] == "txt"
            return httpx.Response(status, json=body)

        return real(transport=httpx.MockTransport(handler), **kwargs)

    return factory


async def test_remote_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "a.txt"
    path.write_text("hello")
    monkeypatch.setattr(sandbox.httpx, "AsyncClient", _answer(200, {"page_count": 1, "blocks": []}))
    assert (await sandbox.run_remote("http://parser:8200/", "txt", path, "eng", 5))[
        "page_count"
    ] == 1

    monkeypatch.setattr(
        sandbox.httpx, "AsyncClient", _answer(422, {"error": "corrupt_file", "rejected": True})
    )
    with pytest.raises(Rejected):
        await sandbox.run_remote("http://parser:8200", "txt", path, "eng", 5)
    monkeypatch.setattr(
        sandbox.httpx, "AsyncClient", _answer(422, {"error": "parser_timeout", "rejected": False})
    )
    with pytest.raises(PermanentError) as failed:
        await sandbox.run_remote("http://parser:8200", "txt", path, "eng", 5)
    assert not isinstance(failed.value, Rejected)
    monkeypatch.setattr(sandbox.httpx, "AsyncClient", _answer(413, {}))
    with pytest.raises(Rejected, match="too_large"):
        await sandbox.run_remote("http://parser:8200", "txt", path, "eng", 5)
    # A broken parser service is a temporary problem: the stage is retried, not failed.
    monkeypatch.setattr(sandbox.httpx, "AsyncClient", _answer(503, {}))
    with pytest.raises(httpx.HTTPStatusError):
        await sandbox.run_remote("http://parser:8200", "txt", path, "eng", 5)


# --- reranker ----------------------------------------------------------------------------


async def test_reranker_client_checks_what_comes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    assert reranker_for(Settings(reranker="off")) is None
    reranker = reranker_for(Settings(reranker="http"))
    assert isinstance(reranker, HttpReranker)
    real = REAL_CLIENT

    def returning(scores: list[Any]) -> Any:
        def factory(**kwargs: Any) -> httpx.AsyncClient:
            def handler(request: httpx.Request) -> httpx.Response:
                return httpx.Response(200, text=json.dumps({"scores": scores}))  # NaN allowed

            return real(transport=httpx.MockTransport(handler), **kwargs)

        return factory

    monkeypatch.setattr("app.ai.retrieval.rerank.httpx.AsyncClient", returning([0.9, 0.1]))
    assert await reranker.scores("q", ["a", "b"]) == [0.9, 0.1]
    monkeypatch.setattr("app.ai.retrieval.rerank.httpx.AsyncClient", returning([0.9]))
    with pytest.raises(ValueError, match="invalid scores"):
        await reranker.scores("q", ["a", "b"])
    monkeypatch.setattr("app.ai.retrieval.rerank.httpx.AsyncClient", returning([0.9, float("nan")]))
    with pytest.raises(ValueError, match="invalid scores"):
        await reranker.scores("q", ["a", "b"])


# --- breached passwords ------------------------------------------------------------------


async def test_breached_password_lookup_sends_only_a_hash_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib

    password = "correct horse battery staple"  # noqa: S105
    digest = hashlib.sha1(password.encode(), usedforsecurity=False).hexdigest().upper()
    seen: list[str] = []
    real = REAL_CLIENT

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(200, text=f"{digest[5:]}:42\nABCDEF:1")

        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(passwords.httpx, "AsyncClient", factory)
    with pytest.raises(passwords.WeakPassword, match="breaches"):
        await passwords.check_policy(password, "someone@acme.example", check_breached=True)
    assert seen == [f"https://api.pwnedpasswords.com/range/{digest[:5]}"]
    assert password not in seen[0] and digest[5:] not in seen[0]


async def test_breached_password_lookup_is_advisory(monkeypatch: pytest.MonkeyPatch) -> None:
    real = REAL_CLIENT

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("offline")

        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(passwords.httpx, "AsyncClient", factory)
    await passwords.check_policy("Unusual-Pass-8xq", "someone@acme.example", check_breached=True)


# --- mail --------------------------------------------------------------------------------


class FakeSmtp:
    log: list[tuple[str, Any]] = []

    def __init__(self, host: str, port: int, timeout: int = 0, context: Any = None) -> None:
        self.log.append(("connect", (type(self).__name__, host, port, context is not None)))

    def __enter__(self) -> "FakeSmtp":
        return self

    def __exit__(self, *_: Any) -> None:
        self.log.append(("quit", None))

    def starttls(self, context: ssl.SSLContext) -> None:
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        self.log.append(("starttls", None))

    def login(self, user: str, password: str) -> None:
        self.log.append(("login", user))

    def send_message(self, message: EmailMessage) -> None:
        self.log.append(("send", message["To"]))


class FakeSmtpSsl(FakeSmtp):
    pass


async def test_mail_uses_tls_and_signs_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSmtpSsl)
    FakeSmtp.log = []
    settings = Settings(
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_starttls=True,
        smtp_username="eap",
        smtp_password=SecretStr("pw"),
    )
    await mail.send_password_link(settings, "a@acme.example", "tok", invite=False)
    assert [entry[0] for entry in FakeSmtp.log] == ["connect", "starttls", "login", "send", "quit"]

    FakeSmtp.log = []
    await mail.send_password_link(
        Settings(smtp_host="smtp.example.com", smtp_port=465), "a@x", "t", True
    )
    assert FakeSmtp.log[0] == ("connect", ("FakeSmtpSsl", "smtp.example.com", 465, True))
    assert "starttls" not in [entry[0] for entry in FakeSmtp.log]

    FakeSmtp.log = []
    await mail.send_password_link(Settings(), "a@x", "t", True)  # the development catcher
    assert [entry[0] for entry in FakeSmtp.log] == ["connect", "send", "quit"]


async def test_mail_failures_do_not_break_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any, **__: Any) -> None:
        raise OSError("no route")

    monkeypatch.setattr(smtplib, "SMTP", broken)
    await mail.send_password_link(Settings(), "a@x", "t", True)  # logged, not raised


# --- tokenizer -------------------------------------------------------------------------


async def test_token_counts_come_from_the_model_server(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ingestion import services

    sent: list[int] = []

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            texts = json.loads(request.content)["texts"]
            sent.append(len(texts))
            return httpx.Response(200, json={"counts": [len(t) for t in texts]})

        return REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(services.httpx, "AsyncClient", factory)
    tokenizer = services.tokenizer_for(Settings(embedding_provider="http"), "BAAI/bge-m3")
    assert await tokenizer.count(["ab"] * 70) == [2] * 70
    assert sent == [64, 6]  # batched like embeddings

    def short(**kwargs: Any) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"counts": [1]})

        return REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(services.httpx, "AsyncClient", short)
    with pytest.raises(PermanentError, match="invalid_token_counts"):
        await tokenizer.count(["a", "b"])
    estimate = services.tokenizer_for(Settings(embedding_provider="fake"), "x")
    assert await estimate.count(["one two"]) == [2]


# --- virus scanner and embeddings ------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "raised"),
    [
        (b"stream: OK\0", None),
        (b"stream: Eicar-Signature FOUND\0", Rejected),
        (b"INSTREAM size limit exceeded. ERROR\0", PermanentError),
        (b"stream: lstat() failed. ERROR\0", RuntimeError),
    ],
)
async def test_virus_scan_replies(
    tmp_path: Path, reply: bytes, raised: type[Exception] | None
) -> None:
    import asyncio

    from app.ingestion import services

    received = bytearray()

    async def clamd(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while not received.endswith(b"\0\0\0\0"):
            received.extend(await reader.read(65536))
        writer.write(reply)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(clamd, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    path = tmp_path / "f.txt"
    path.write_bytes(b"x" * 70_000)  # more than one chunk
    settings = Settings(clamav_host="127.0.0.1", clamav_port=port)
    async with server:
        if raised is None:
            await services.scan(settings, path)
        else:
            with pytest.raises(raised):
                await services.scan(settings, path)
    assert received.startswith(b"zINSTREAM\0")


async def test_embedding_client_and_vector_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ingestion import services

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            texts = json.loads(request.content)["texts"]
            return httpx.Response(
                200, json={"vectors": [[1.0, 0.0]] * len(texts), "model_version": "m@1"}
            )

        return REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(services.httpx, "AsyncClient", factory)
    embedder = services.embedder_for(Settings(embedding_provider="http"), "BAAI/bge-m3")
    assert await services.embed_all(embedder, ["a", "b"], 2) == ([[1.0, 0.0]] * 2, "m@1")
    with pytest.raises(PermanentError, match="invalid_embeddings"):
        await services.embed_all(embedder, ["a"], 3)  # wrong dimension
    fake = services.embedder_for(Settings(embedding_provider="fake"), "x")
    vectors, version = await fake.embed(["a"])
    assert version == "fake@1" and len(vectors[0]) == 1024
