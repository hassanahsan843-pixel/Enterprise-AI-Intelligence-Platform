"""Stands in for Ollama in browser tests, so answers are fast and repeatable.

Answers with the first sentence of the first source. A question containing "slowly" makes it
stall, so that stopping can be tested.
"""

import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = body["messages"][-1]["content"]
        found = re.search(r'<source id="(S\d+)"[^>]*>\n(.*?)\n</source>', prompt, re.DOTALL)
        reply = "NOT_FOUND"
        if found:
            line = found.group(2).strip().splitlines()[-1]
            sentence = re.split(r"(?<=[.!?])\s", line)[0].rstrip(".!?")
            reply = f"{sentence} [{found.group(1)}]."
        question = prompt.rsplit("<question>", 1)[-1]
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        if "slowly" in question:
            for _ in range(60):
                time.sleep(0.5)
                self.write({"message": {"content": " "}})
        self.write({"message": {"content": reply}})
        self.write({"message": {"content": ""}, "done": True,
                    "prompt_eval_count": len(prompt) // 4, "eval_count": len(reply) // 4})  # fmt: skip

    def write(self, line: dict) -> None:
        self.wfile.write(json.dumps(line).encode() + b"\n")
        self.wfile.flush()


ThreadingHTTPServer(("0.0.0.0", 11434), Handler).serve_forever()
