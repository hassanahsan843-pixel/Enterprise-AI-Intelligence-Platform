"""Exploratory fuzzing of every API route with boundary and hostile inputs.

    EAP_SEED_PASSWORD=... python fuzz_api.py --tenant e2e-fuzz-1 --spec ../../docs/api/openapi.json

Signs in as each throwaway account and sends odd path ids, query values and bodies to every
operation. A server error (5xx), a response that is not problem+json on failure, or a
stack trace in the body is a finding. The script never deletes anything outside the tenant.
"""

import argparse
import json
import os
import sys
from typing import Any
from urllib.parse import quote

import httpx

PATH_VALUES = [
    "00000000-0000-0000-0000-000000000000",
    "not-a-uuid",
    "..%2F..%2Fetc%2Fpasswd",
    "1' OR '1'='1",
    "a" * 300,
    "%00",
    "\u202e\u0000",
]
QUERY_VALUES: dict[str, list[Any]] = {
    "limit": [0, -1, 1, 100, 101, 10**9, "abc"],
    "cursor": ["garbage", "2026-01-01|nope", "|", "x" * 2000],
    "q": ["", "%", "_", "' OR 1=1 --", "x" * 5000, "\u0000"],
    "format": ["pdf", "../x", ""],
}
STRINGS = ["", " ", "x" * 100_000, "\u0000\u202e", "<script>alert(1)</script>", "' OR 1=1 --",
           "{{7*7}}", "😀" * 50, "-1", "1e309"]  # fmt: skip
BODIES: list[Any] = [
    None,
    {},
    [],
    "text",
    0,
    {"unexpected": True},
    {"a": {"b": {"c": [1] * 1000}}},
]
LEAKS = ("Traceback", "sqlalchemy", "asyncpg", 'File "/', "psycopg", "SELECT ")


def bodies_for(schema: dict[str, Any] | None, components: dict[str, Any]) -> list[Any]:
    found = list(BODIES)
    if not schema:
        return found
    if "$ref" in schema:
        schema = components[schema["$ref"].split("/")[-1]]
    props = schema.get("properties", {})
    if props:
        for value in STRINGS + [None, -1, 2**63, True, [], {}]:
            found.append({name: value for name in props})
    return found


def check(
    findings: list[str], who: str, method: str, url: str, response: httpx.Response
) -> None:
    text = response.text[:5000]
    where = f"{who} {method} {url[:120]} -> {response.status_code}"
    if response.status_code == 501:
        findings.append(f"NOT IMPLEMENTED {method} {url.split('/')[3]}")
    elif response.status_code >= 500:
        findings.append(f"SERVER ERROR {where}: {text[:300]}")
    elif response.status_code >= 400:
        kind = response.headers.get("content-type", "")
        if "json" in kind and "problem" not in kind:
            findings.append(f"NOT PROBLEM+JSON {where}")
    if any(leak in text for leak in LEAKS):
        findings.append(f"INTERNALS LEAKED {where}: {text[:300]}")


def run(args: argparse.Namespace) -> int:
    with open(args.spec, encoding="utf-8") as handle:
        spec = json.loads(handle.read())
    components = spec.get("components", {}).get("schemas", {})
    findings: list[str] = []
    sent = 0
    for mailbox in args.accounts.split(","):
        with httpx.Client(base_url=args.base, timeout=30) as client:
            login = client.post(
                "/api/v1/auth/login",
                json={
                    "tenant_slug": args.tenant,
                    "email": f"{mailbox}@{args.tenant}.example",
                    "password": os.environ["EAP_SEED_PASSWORD"],
                },
            )
            if login.status_code != 200:
                print(f"login {mailbox}: {login.status_code}", file=sys.stderr)
                continue
            headers = {"X-CSRF-Token": client.cookies.get("eap_csrf", "")}
            for path, operations in spec["paths"].items():
                if any(
                    part in path
                    for part in ("/auth/logout", "/auth/sessions", "/users/me/sessions")
                ):
                    continue  # would end the fuzzing session itself
                for method, op in operations.items():
                    if method not in ("get", "post", "put", "patch", "delete"):
                        continue
                    params = [p for p in op.get("parameters", []) if p["in"] == "path"]
                    urls = [path]
                    for value in PATH_VALUES if params else []:
                        url = path
                        for p in params:
                            url = url.replace(
                                "{" + p["name"] + "}", quote(value, safe="%")
                            )
                        urls.append(url)
                    if params:
                        urls = urls[1:]
                    queries = [{}] + [
                        {p["name"]: v}
                        for p in op.get("parameters", [])
                        if p["in"] == "query"
                        for v in QUERY_VALUES.get(p["name"], ["x" * 3000, "", "-1"])
                    ]
                    content = op.get("requestBody", {}).get("content", {})
                    schema = content.get("application/json", {}).get("schema")
                    bodies = (
                        bodies_for(schema, components)
                        if "application/json" in content
                        else [None]
                    )
                    for url in urls:
                        for query in queries:
                            for body in bodies if method != "get" else [None]:
                                try:
                                    response = client.request(
                                        method.upper(), url, params=query,
                                        headers={**headers, "content-type": "application/json"},
                                        content=None if body is None else json.dumps(body),
                                    )  # fmt: skip
                                except (httpx.HTTPError, httpx.InvalidURL) as exc:
                                    findings.append(
                                        f"TRANSPORT {mailbox} {method} {url}: {exc!r}"
                                    )
                                    continue
                                sent += 1
                                if response.status_code == 429:
                                    findings.append(
                                        f"RATE LIMITED {mailbox} {method} {url}"
                                    )
                                    continue
                                check(findings, mailbox, method.upper(), url, response)
    unique = sorted(set(findings))
    print(f"{sent} requests, {len(unique)} findings")
    for line in unique:
        print(line)
    known = ("RATE LIMITED", "NOT IMPLEMENTED")
    return 1 if any(not f.startswith(known) for f in unique) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--accounts", default="employee,knowledge")
    parser.add_argument("--spec", default="docs/api/openapi.json")
    sys.exit(run(parser.parse_args()))
