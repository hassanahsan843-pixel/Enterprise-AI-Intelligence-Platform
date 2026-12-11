"""Fail when a committed evaluation report is below its gate. Run: python evaluation/gates.py"""

import json
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).parent


def main() -> int:
    failed = 0
    reports: dict[str, object] = {}
    for gate in yaml.safe_load((HERE / "gates.yaml").read_text(encoding="utf-8")):
        name = gate["report"]
        if name not in reports:
            file = HERE / "reports" / f"{name}.json"
            reports[name] = json.loads(file.read_text(encoding="utf-8"))
        value = reports[name]
        try:
            for key in gate["path"]:
                value = value[key]  # type: ignore[index]
            ok = gate.get("min", value) <= value <= gate.get("max", value)
        except KeyError:
            value, ok = "missing", False
        failed += not ok
        bound = f">= {gate['min']}" if "min" in gate else f"<= {gate['max']}"
        print(f"{'PASS' if ok else 'FAIL'}  {gate['name']}: {value} (needs {bound})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
