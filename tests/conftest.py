"""Keep pytest (if ever run at the repo root) out of the fixture sample repo.

tests/fixture is audit *data* — its own tests/ directory deliberately fails
to import (flask is not installed here). This conftest prevents pytest from
collecting it; the real runner is tests/run_tests.py.
"""

collect_ignore_glob = ["fixture*", "fixture-repo*"]
