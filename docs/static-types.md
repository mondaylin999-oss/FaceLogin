# Gradual static typing (task 136)

Install `requirements-dev.txt` and `requirements-ci.txt`, then run:

```text
python -m mypy
python -m pytest tests/test_static_types.py --tb=short
```

The CI quality job checks the following explicit targets before the test suite:

- Password-auth routes: routes/auth.py, including Flask response contracts.
- Authentication/history services: auth_service.py and login_service.py.
- Typed service outcomes: domain_models.py; JSON helpers: utils/responses.py.
- Database models: models/user.py and models/login_log.py, with typed SQLAlchemy
  column descriptors and safe/public TypedDict serialization shapes.
- Persistence helpers: the history query boundary in login_service.py uses
  Query[LoginLog]; utils/transactions.py declares context-manager contracts.
  There is no separate repository package in this application; these are the
  existing repository responsibilities, not a new abstraction added for typing.
- Configuration: config.py and app_factory/configuration.py.
- Deployment validation: verify/ci_checks.py.

Within this boundary, all functions need parameter/return types and generic
containers need type arguments. Explicit targets cross-check each other even
with local follow_imports=skip overrides; unselected local modules are not
followed yet, but installed typed Flask/SQLAlchemy imports retain their types. There
is no blanket ignore_errors or global missing-import suppression. Flask-Login's
untyped external API has a named missing-import override. PyYAML stubs are pinned.
No SQLAlchemy 1.x mypy plugin is used.

The ORM still uses its existing db.Column mappings: Mapped annotations describe
column values and SQL expression descriptors without changing tables, column
types, defaults, relationships, or migrations. Two query casts bridge
Flask-SQLAlchemy's dynamic query handle and its non-generic pagination API.
Framework Pagination items, Flask config,
extension singletons, unconverted relationships and excluded modules retain
dynamic/Any behavior; ORM constructor keyword validation is not guaranteed.
This is gradual typing, not end-to-end strict typing or input validation.

The lockout check now narrows one local nullable timestamp per decision instead
of repeatedly reading/converting an optional field. Authentication policy and
error messages remain unchanged.

Contract tests invoke the real pinned mypy against all configured targets plus
parse-only temporary fixtures. Valid calls pass. Thirteen deliberately invalid
calls/assignments must fail at their own line with the expected error code,
covering route, service, query, model, nullable authentication result,
configuration, transaction, and response boundaries. Fixtures are never executed
and contain no real credentials or biometric records. These tests skip when CI
tooling is absent; CI installs it, so they run in the quality job.

Expand the target list module-by-module, add real types/stubs at each boundary,
and add positive/negative contract cases. Do not silence errors or add casts just
to green-light a new target. Existing security findings and concurrency/input
expected failures are separate unresolved issues; typing does not fix them.
