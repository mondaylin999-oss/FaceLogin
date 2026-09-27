# Formatting and linting (task 137)

```text
python -m pip install -r requirements-ci.txt
python -m black --check .
python -m ruff check .
```

To format locally, use `python -m black .`. Lint fixes should be reviewed before
applying; CI checks only and does not rewrite files. Black 26.5.1 and Ruff 0.16.9
are pinned in requirements-ci.txt and required by pyproject.toml. Both target
Python 3.10 and use an 88-character line length. Black handles layout/wrapping;
Ruff enables E4, E7, E9, and all Pyflakes F rules, including unused imports,
undefined names and duplicate definitions. No broad new lint suppressions were
added. Existing targeted exceptions remain (for example, imports after pytest
path setup and optional test fixtures).

All project Python is covered: root entry points, app_factory, models, routes,
services, utilities, tests, and verification scripts. Virtual environments,
node_modules and .claude local copies are excluded. Default tool exclusions also
protect caches/build output. The prior five-file Black include restriction is
removed; arbitrary new Python modules are checked without updating an allowlist.

The GitHub quality job already runs both checks on every pull request and main
push, alongside typing and tests. Rulesets/required status checks still need to
be configured in GitHub to block merges; these checks do not control deployments.

The repository was formatted using Black's default safe mode (not --fast).
Unused imports were removed and two placeholder-free f-strings simplified.
The face-index MatchResult re-export and imported browser fixtures are explicit
same-name aliases so linting does not remove behavior needed by their consumers.
The existing pytest path-setup E402 exception now sits on the first line of its
multiline import, where Ruff can recognize it after formatting.

Optional quality-gate tests run the real pinned tools against temporary fixtures.
They prove bad layout, unused imports, undefined names, and multiple statements
fail without rewriting inputs. A format-then-check test compares ASTs and checks
idempotence and lint acceptance. They skip without requirements-ci.txt tooling;
the CI quality job installs those tools. Existing security findings and strict
known-failure tests remain unrelated and unresolved.

Local verification checks all 104 project Python files. The 80 format-only tracked
files also passed an AST-equivalence comparison against their pre-task Git version;
eight files with small lint edits were reviewed separately. The focused quality,
pipeline and type-contract tests passed (16 tests), as did all six Chromium/axe
tests. These Windows results do not confirm the remote Linux workflow passed.
