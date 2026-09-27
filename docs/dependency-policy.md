# Dependency scanning and update policy (task 138)

```text
python -m pip install -r requirements-ci.txt
python verify/dependency_checks.py
npm ci --prefix tests/browser_tools --ignore-scripts --no-fund --no-audit
python verify/dependency_checks.py --ecosystem npm
```

The existing CI security job now checks the resolved Python environment with
pinned pip-audit 2.10.1, installed license metadata, and pip's outdated-package
report. A separate read-only browser-dependencies job checks the integrity-locked
axe-core test dependency using npm audit, lockfile license metadata and npm
outdated. Both run on every PR/main push and manual dispatch, without secrets.
The Python CI environment contains Linux production/face dependencies plus CI
tools; a developer's environment may also contain optional/dev/unrelated packages.
Results describe that environment, not an exhaustive deployment SBOM.

JSON console reports contain package names, versions, reviewed license labels,
advisory IDs/fix versions, outdated versions and fixed error categories only.
Descriptions, authors, local paths, index URLs and raw subprocess logs are not
copied. Commands have a three-minute timeout; warning/error output, malformed
JSON, empty/mismatched Python audit inventories, skipped packages and inconsistent
exit codes fail closed. Outdated scans still run if the vulnerability scan fails.
Scan failures cannot be reported as a clean audit.

Exit 0 means no detected vulnerabilities, no license review items and complete
scans. Exit 1 means vulnerabilities or license review required. Exit 2 means a
scan/inventory failure. Outdated packages alone are advisory, not a failed gate:
the newest release may conflict with compatibility/version constraints. No
automatic --fix, package installation/upgrades, or advisory-ID exclusions occur.

## License review

deploy/DEPENDENCY_LICENSES.json is a conservative metadata-review policy. Only
listed SPDX expressions or listed legacy classifier labels pass automatically.
License-Expression takes precedence; conflicting/unrecognized nonempty License
text, missing metadata, unsupported expressions and other classifiers require
review. Expressions are matched exactly, not interpreted with a permissive OR
shortcut. MPL-2.0 is listed only for browser test tooling; it is not approved as
an unrestricted production license. Metadata matching is **not legal approval or
proof of compliance**: verify upstream license files, notices, redistribution
conditions and bundled/native component licenses before release. Review changes
to this policy in a PR; do not add blanket UNKNOWN entries to obtain a green job.

Face model weights downloaded outside pip/npm, operating-system libraries and
external services are not covered. Review model permissions independently.
Python transitive dependencies are not fully locked yet; Linux and Windows
inventories can differ. npm's package-lock.json provides exact versions/integrity;
CI installs it with package scripts disabled before scanning.

## Update workflow

1. Review dependency findings at least weekly, and before a public release.
2. Triage high/critical advisories the same working day; assess reachability,
   exposure and a safe mitigation. Target verified security fixes within 48 hours
   for urgent exploitable issues, seven days for other high-risk issues, and
   thirty days for lower-risk findings. These are project targets, not a guarantee.
3. Review non-security outdated packages monthly. Read upstream release notes,
   Python/platform support and face-runtime compatibility before changing bounds.
4. Update direct requirements and npm lockfiles in small reviewable PRs. Check
   transitive changes, licenses and notices. Never blindly upgrade to latest.
5. Run formatting/lint/type gates, SQLite coverage, real PostgreSQL 16/18,
   browser/axe, image/liveness and threshold regressions. Then run staging health,
   model readiness and authentication smoke checks before production promotion.
6. Preserve a tested rollback path. Record any deferred finding with owner,
   reason, mitigation and review date; deferral does not silently exempt CI.

GitHub required checks/rulesets must be configured separately to block merges.
Existing provider auto-deploy is unchanged: directly pushing main can deploy even
with red dependency/security jobs. This task does not upgrade dependencies or
resolve previously reported vulnerabilities/source findings.

Local live scans completed without scanner errors: 105 installed Python
distributions, 49 advisory rows (including duplicates), 33 outdated packages and
29 license-metadata review items. These are environment findings, not 49 unique
production vulnerabilities or 29 proven license violations. The locked axe-core
scan had no vulnerability/outdated findings. Remote Linux results can differ.

Primary references: [pip-audit](https://github.com/pypa/pip-audit),
[Python license metadata](https://packaging.python.org/en/latest/specifications/core-metadata/),
[pip outdated reporting](https://pip.pypa.io/en/stable/cli/pip_list/).
