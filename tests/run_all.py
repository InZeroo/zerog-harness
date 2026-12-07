#!/usr/bin/env python3
"""Run all portable zerog-harness test suites."""
import os
import subprocess
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SUITES = [
    "test_agy_delegar.py",
    "test_agy_parche.py",
    "test_lectura_grande.py",
    "test_rescate_compactacion.py",
    "test_subagentes_antigravity.py",
    "test_auditar_modelos.py",
    "test_install.py",
]


def main() -> int:
    for name in SUITES:
        path = os.path.join(TESTS_DIR, name)
        print(f"=== Running {name} ===")
        r = subprocess.run([sys.executable, path], capture_output=True, text=True, encoding="utf-8")
        if r.stdout.strip():
            print(r.stdout.strip())
        if r.returncode != 0:
            if r.stderr.strip():
                print("STDERR:", r.stderr.strip(), file=sys.stderr)
            print(f"FAILED: {name} (exit {r.returncode})", file=sys.stderr)
            return r.returncode
    print(f"\nALL {len(SUITES)}/{len(SUITES)} ZEROG-HARNESS TEST SUITES PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
