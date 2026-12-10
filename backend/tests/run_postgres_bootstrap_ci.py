"""Run the existing seven PostgreSQL-only workspace bootstrap cases in CI."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree


TEST_FILE = "tests/test_workspace_bootstrap.py"
CASES = (
    *(
        f"test_concurrent_first_workspace_and_documents_requests[{seed}-{repetition}]"
        for seed in ("no-user", "existing-user")
        for repetition in range(3)
    ),
    "test_postgres_unrelated_integrity_error_is_propagated_and_rolled_back",
)


def require_all_passed(report: Path) -> None:
    cases = ElementTree.parse(report).findall(".//testcase")
    if sorted(case.get("name", "") for case in cases) != sorted(CASES) or any(
        child.tag in {"skipped", "failure", "error"} for case in cases for child in case
    ):
        raise SystemExit("Expected each of the seven PostgreSQL bootstrap cases to pass exactly once.")


def main() -> None:
    if not os.environ.get("AURA_TEST_BOOTSTRAP_DATABASE_URL"):
        raise SystemExit("AURA_TEST_BOOTSTRAP_DATABASE_URL is required for the PostgreSQL cases.")

    with TemporaryDirectory() as directory:
        report = Path(directory) / "bootstrap.xml"
        result = subprocess.run(
            [
                sys.executable, "-m", "pytest", "-v", "--strict-markers",
                f"--junitxml={report}", *(f"{TEST_FILE}::{case}" for case in CASES),
            ],
            check=False,
        )
        if result.returncode:
            raise SystemExit(result.returncode)
        require_all_passed(report)
    print("Verified seven PostgreSQL bootstrap cases passed.")


if __name__ == "__main__":
    main()
