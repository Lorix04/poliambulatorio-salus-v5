"""F47 fail-closed manual role review gate.

F47 deliberately does *not* automate the human verdict.  It prepares a review
workspace from the canonical role manifest and validates that a reviewer has
completed every role/boundary check against a live Docker Compose runtime using
synthetic data.  A generated template is always PENDING and therefore can never
pass the gate by itself.

Typical workflow:

    python tests_v2/run_f47_manual_role_review.py --init-review \
        --review-dir build/manual-role-review/f47

    # Human reviewer runs the documented checks, adds evidence files and edits
    # review.json from PENDING to PASS/FAIL.

    python tests_v2/run_f47_manual_role_review.py \
        --review-dir build/manual-role-review/f47 \
        --acknowledge-manual-review F47_MANUAL_ROLE_REVIEWED

The explicit acknowledgement, manifest hash binding and evidence checksum report
make stale/copied evidence visible.  This is a process gate, not a cryptographic
identity/signature system.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "tests_v2" / "f47_role_review_manifest.json"
DEFAULT_REVIEW_DIR = ROOT / "build" / "manual-role-review" / "f47"
ACKNOWLEDGEMENT = "F47_MANUAL_ROLE_REVIEWED"
VALID_CHECK_STATUSES = {"PASS", "FAIL", "PENDING", "BLOCKED"}
VALID_FINDING_STATUSES = {"OPEN", "RESOLVED", "ACCEPTED"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"missing file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def load_manifest() -> dict[str, Any]:
    manifest = load_json(MANIFEST_PATH)
    if manifest.get("phase") != "F47" or manifest.get("schema_version") != 1:
        raise ValueError("unsupported F47 role review manifest")
    if manifest.get("policy", {}).get("manual_acknowledgement") != ACKNOWLEDGEMENT:
        raise ValueError("manifest acknowledgement does not match runner policy")
    return manifest


def parse_role_codes_from_identity() -> tuple[str, ...]:
    source = (ROOT / "app/v2/identity/service.py").read_text(encoding="utf-8")
    match = re.search(r"ROLE_CODES\s*=\s*\((.*?)\)\s*\n", source, re.S)
    if not match:
        raise ValueError("cannot locate ROLE_CODES in Identity service")
    return tuple(re.findall(r'"([A-Z_]+)"', match.group(1)))


def parse_router_routes() -> dict[str, set[str]]:
    source = (ROOT / "frontend/v2/js/router.mjs").read_text(encoding="utf-8")
    rows = re.findall(r'\["([^"]+)",\s*"[^"]+",\s*"([A-Z_]+|public)"\]', source)
    result: dict[str, set[str]] = {}
    for path, role in rows:
        if role in {"public", "STAFF_ANY"}:
            continue
        result.setdefault(role, set()).add(path)
    return result


def validate_manifest(manifest: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    policy = manifest.get("policy", {})
    required_roles = policy.get("required_roles")
    identity_roles = list(parse_role_codes_from_identity())
    if required_roles != identity_roles:
        errors.append(f"role catalog drift: manifest={required_roles!r} identity={identity_roles!r}")

    roles = manifest.get("roles")
    if not isinstance(roles, list):
        return [*errors, "manifest.roles must be a list"]
    role_codes = [row.get("role_code") for row in roles if isinstance(row, dict)]
    if role_codes != identity_roles:
        errors.append(f"role review ordering/inventory drift: {role_codes!r}")

    router = parse_router_routes()
    if set(router) != set(identity_roles):
        errors.append(f"protected router role inventory drift: {sorted(router)}")

    expected_context = {
        "PATIENT": "PATIENT",
        "RECEPTION": "STAFF",
        "DOCTOR": "STAFF",
        "NURSE": "STAFF",
        "HEALTH_MANAGER": "STAFF",
        "AUDITOR": "STAFF",
        "SYSADMIN": "ADMINISTRATION",
    }
    expected_login = {
        "PATIENT": "/patient/login",
        "RECEPTION": "/staff/login",
        "DOCTOR": "/staff/login",
        "NURSE": "/staff/login",
        "HEALTH_MANAGER": "/staff/login",
        "AUDITOR": "/staff/login",
        "SYSADMIN": "/administration/login",
    }
    expected_landing = {
        "PATIENT": "/app/patient/home",
        "RECEPTION": "/app/reception/today",
        "DOCTOR": "/app/doctor/today",
        "NURSE": "/app/nurse/today",
        "HEALTH_MANAGER": "/app/manager/organization",
        "AUDITOR": "/app/auditor/audit",
        "SYSADMIN": "/administration/users",
    }

    seen_check_ids: set[str] = set()
    seen_evidence_paths: set[str] = set()
    for role in roles:
        if not isinstance(role, dict):
            errors.append("manifest role entry is not an object")
            continue
        code = role.get("role_code")
        if code not in expected_context:
            errors.append(f"unknown role entry: {code!r}")
            continue
        if role.get("account_context") != expected_context[code]:
            errors.append(f"{code}: account_context drift")
        if role.get("login_path") != expected_login[code]:
            errors.append(f"{code}: login_path drift")
        if role.get("landing_path") != expected_landing[code]:
            errors.append(f"{code}: landing_path drift")
        allowed = set(role.get("allowed_route_patterns") or [])
        if allowed != router.get(code, set()):
            errors.append(
                f"{code}: protected route coverage drift: manifest={sorted(allowed)} router={sorted(router.get(code, set()))}"
            )
        forbidden = role.get("representative_forbidden_route")
        if forbidden in allowed or not isinstance(forbidden, str) or not forbidden.startswith("/"):
            errors.append(f"{code}: invalid representative_forbidden_route")
        checks = role.get("checks")
        if not isinstance(checks, list) or len(checks) < 4:
            errors.append(f"{code}: at least four manual checks are required")
            continue
        for check in checks:
            if not isinstance(check, dict):
                errors.append(f"{code}: check is not an object")
                continue
            check_id = check.get("id")
            if not isinstance(check_id, str) or not check_id.startswith(code + "-"):
                errors.append(f"{code}: invalid check id {check_id!r}")
            elif check_id in seen_check_ids:
                errors.append(f"duplicate check id {check_id}")
            else:
                seen_check_ids.add(check_id)
            evidence = check.get("evidence")
            if not isinstance(evidence, list) or not evidence:
                errors.append(f"{check_id}: evidence list is required")
                continue
            for relative in evidence:
                path = Path(str(relative))
                if path.is_absolute() or ".." in path.parts:
                    errors.append(f"{check_id}: unsafe evidence path {relative!r}")
                normalized = path.as_posix()
                if normalized in seen_evidence_paths:
                    errors.append(f"duplicate evidence path {normalized}")
                seen_evidence_paths.add(normalized)
    return errors


def template_review(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "phase": "F47",
        "manifest_sha256": sha256_file(MANIFEST_PATH),
        "reviewer": {
            "name": "",
            "reviewed_at": "",
            "human_confirmation": False,
        },
        "environment": {
            "runtime_kind": manifest["policy"]["runtime_kind"],
            "base_url": "",
            "commit_sha": "",
            "browser": "",
            "os": "",
            "synthetic_data": True,
        },
        "roles": [
            {
                "role_code": role["role_code"],
                "account_alias": f"synthetic-{role['role_code'].lower().replace('_', '-')}",
                "checks": [
                    {
                        "id": check["id"],
                        "status": "PENDING",
                        "notes": "",
                        "evidence": list(check["evidence"]),
                    }
                    for check in role["checks"]
                ],
            }
            for role in manifest["roles"]
        ],
        "findings": [],
    }


def checklist_markdown(manifest: dict[str, Any]) -> str:
    lines = [
        "# F47 — Manual Role Review checklist",
        "",
        "> Questa checklist deve essere eseguita da una persona su runtime Docker Compose live con soli dati sintetici.",
        "> Non inserire password, cookie, token, CSRF o dati reali nelle evidence.",
        "",
        "## Prerequisiti",
        "",
        "- stack release candidate avviato con `compose.v2.yml`;",
        "- database demo/test isolato e dati sintetici;",
        "- un account distinto per ciascuno dei sette ruoli;",
        "- DevTools aperti per console/network nei probe di boundary;",
        "- screenshot desktop 1440×900 e mobile 390×844 dove richiesto.",
        "",
    ]
    for role in manifest["roles"]:
        lines.extend([
            f"## {role['label']} — `{role['role_code']}`",
            "",
            f"Login: `{role['login_path']}` — landing attesa: `{role['landing_path']}`.",
            "",
            f"Boundary sensibile: {role['sensitive_boundary']}",
            "",
        ])
        for check in role["checks"]:
            lines.extend([
                f"### [ ] {check['id']} — {check['title']}",
                "",
                f"**Procedura:** {check['procedure']}",
                "",
                f"**Atteso:** {check['expected']}",
                "",
                "Evidence richieste:",
                *[f"- `{path}`" for path in check["evidence"]],
                "",
            ])
    lines.extend([
        "## Chiusura review",
        "",
        "Compilare `review.json` con reviewer, ambiente, PASS/FAIL e findings. Zero finding Sev1/Sev2 può restare OPEN.",
        "La validazione finale richiede l'acknowledgement esplicito `F47_MANUAL_ROLE_REVIEWED`.",
        "",
    ])
    return "\n".join(lines)


def init_review(review_dir: Path, manifest: dict[str, Any], *, force: bool) -> int:
    if review_dir.exists():
        if not force:
            print(f"F47 review directory already exists: {review_dir}", file=sys.stderr)
            print("Use --force only to intentionally replace an unsubmitted template.", file=sys.stderr)
            return 2
        shutil.rmtree(review_dir)
    (review_dir / "evidence").mkdir(parents=True, exist_ok=True)
    review = template_review(manifest)
    (review_dir / "review.json").write_text(
        json.dumps(review, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (review_dir / "checklist.md").write_text(checklist_markdown(manifest), encoding="utf-8")
    for role in manifest["roles"]:
        for check in role["checks"]:
            for relative in check["evidence"]:
                (review_dir / "evidence" / Path(relative).parent).mkdir(parents=True, exist_ok=True)
    print(f"F47 manual review template created: {review_dir}")
    print("Status is intentionally PENDING; generated templates never satisfy the gate.")
    return 0


def parse_timestamp(value: str) -> bool:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def validate_review(review_dir: Path, manifest: dict[str, Any], acknowledgement: str) -> tuple[list[str], dict[str, Any]]:
    errors = validate_manifest(manifest)
    evidence_hashes: dict[str, str] = {}
    try:
        review = load_json(review_dir / "review.json")
    except ValueError as exc:
        return [*errors, str(exc)], {"phase": "F47", "status": "FAIL"}

    if acknowledgement != ACKNOWLEDGEMENT:
        errors.append(f"manual acknowledgement missing; use --acknowledge-manual-review {ACKNOWLEDGEMENT}")
    if review.get("phase") != "F47" or review.get("schema_version") != 1:
        errors.append("review.json phase/schema mismatch")
    observed_manifest_hash = sha256_file(MANIFEST_PATH)
    if review.get("manifest_sha256") != observed_manifest_hash:
        errors.append("review was prepared against a different F47 manifest")

    reviewer = review.get("reviewer") or {}
    if not str(reviewer.get("name") or "").strip():
        errors.append("reviewer.name is required")
    if reviewer.get("human_confirmation") is not True:
        errors.append("reviewer.human_confirmation must be true")
    if not parse_timestamp(str(reviewer.get("reviewed_at") or "")):
        errors.append("reviewer.reviewed_at must be timezone-aware ISO-8601")

    env = review.get("environment") or {}
    expected_runtime = manifest["policy"]["runtime_kind"]
    if env.get("runtime_kind") != expected_runtime:
        errors.append(f"environment.runtime_kind must be {expected_runtime}")
    if env.get("synthetic_data") is not True:
        errors.append("manual review must use synthetic data only")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", str(env.get("commit_sha") or "")):
        errors.append("environment.commit_sha must be a 40-hex commit SHA")
    for field in ("base_url", "browser", "os"):
        if not str(env.get(field) or "").strip():
            errors.append(f"environment.{field} is required")

    review_roles = review.get("roles")
    if not isinstance(review_roles, list):
        errors.append("review.roles must be a list")
        review_roles = []
    review_by_role = {row.get("role_code"): row for row in review_roles if isinstance(row, dict)}
    expected_roles = [row["role_code"] for row in manifest["roles"]]
    if set(review_by_role) != set(expected_roles):
        errors.append(f"review role inventory mismatch: {sorted(review_by_role)}")

    check_results: list[dict[str, Any]] = []
    for role in manifest["roles"]:
        role_code = role["role_code"]
        review_role = review_by_role.get(role_code, {})
        checks = review_role.get("checks") if isinstance(review_role, dict) else []
        if not isinstance(checks, list):
            errors.append(f"{role_code}: review checks must be a list")
            checks = []
        by_id = {row.get("id"): row for row in checks if isinstance(row, dict)}
        expected_ids = [row["id"] for row in role["checks"]]
        if set(by_id) != set(expected_ids):
            errors.append(f"{role_code}: check inventory mismatch")
        manifest_check_by_id = {row["id"]: row for row in role["checks"]}
        for check_id in expected_ids:
            row = by_id.get(check_id, {})
            status = row.get("status")
            if status not in VALID_CHECK_STATUSES:
                errors.append(f"{check_id}: invalid status {status!r}")
            elif status != "PASS":
                errors.append(f"{check_id}: status is {status}, gate requires PASS")
            expected_evidence = manifest_check_by_id[check_id]["evidence"]
            observed_evidence = row.get("evidence")
            if observed_evidence != expected_evidence:
                errors.append(f"{check_id}: evidence inventory drift")
                observed_evidence = expected_evidence
            present: list[str] = []
            for relative in observed_evidence or []:
                path = review_dir / "evidence" / relative
                try:
                    resolved = path.resolve()
                    resolved.relative_to((review_dir / "evidence").resolve())
                except (ValueError, OSError):
                    errors.append(f"{check_id}: unsafe evidence path {relative!r}")
                    continue
                if not path.is_file() or path.stat().st_size == 0:
                    errors.append(f"{check_id}: missing/non-empty evidence {relative}")
                    continue
                digest = sha256_file(path)
                evidence_hashes[relative] = digest
                present.append(relative)
            check_results.append({"id": check_id, "role_code": role_code, "status": status, "evidence": present})

    findings = review.get("findings")
    if not isinstance(findings, list):
        errors.append("findings must be a list")
        findings = []
    finding_ids: set[str] = set()
    normalized_findings: list[dict[str, Any]] = []
    for index, finding in enumerate(findings, start=1):
        if not isinstance(finding, dict):
            errors.append(f"finding #{index} is not an object")
            continue
        fid = str(finding.get("id") or "").strip()
        if not fid or fid in finding_ids:
            errors.append(f"finding #{index} has missing/duplicate id")
        finding_ids.add(fid)
        severity = finding.get("severity")
        if severity not in {1, 2, 3, 4}:
            errors.append(f"{fid or f'finding #{index}'}: severity must be 1..4")
        status = finding.get("status")
        if status not in VALID_FINDING_STATUSES:
            errors.append(f"{fid or f'finding #{index}'}: invalid status {status!r}")
        if severity in set(manifest["policy"]["blocking_severities"]) and status == "OPEN":
            errors.append(f"{fid}: open severity {severity} blocks F47")
        if not str(finding.get("summary") or "").strip():
            errors.append(f"{fid or f'finding #{index}'}: summary is required")
        normalized_findings.append({"id": fid, "severity": severity, "status": status, "summary": finding.get("summary")})

    report = {
        "schema_version": 1,
        "phase": "F47",
        "status": "PASS" if not errors else "FAIL",
        "manifest_sha256": observed_manifest_hash,
        "reviewer": reviewer,
        "environment": env,
        "checks": check_results,
        "findings": normalized_findings,
        "evidence_sha256": dict(sorted(evidence_hashes.items())),
        "errors": errors,
    }
    return errors, report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Prepare or validate the F47 manual role review evidence gate.")
    parser.add_argument("--review-dir", type=Path, default=DEFAULT_REVIEW_DIR)
    parser.add_argument("--init-review", action="store_true", help="Create a PENDING human-review template and evidence directory tree.")
    parser.add_argument("--force", action="store_true", help="Allow --init-review to replace an existing review template.")
    parser.add_argument("--acknowledge-manual-review", default="", help=f"Required for final validation; must equal {ACKNOWLEDGEMENT}.")
    parser.add_argument("--report", type=Path, help="Write machine-readable validation report here; defaults to <review-dir>/validated-report.json.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    review_dir = args.review_dir.resolve()
    try:
        manifest = load_manifest()
        manifest_errors = validate_manifest(manifest)
    except ValueError as exc:
        print(f"F47 manifest invalid: {exc}", file=sys.stderr)
        return 2
    if manifest_errors:
        print("F47 manifest validation FAILED:", file=sys.stderr)
        for error in manifest_errors:
            print(f"- {error}", file=sys.stderr)
        return 2
    if args.init_review:
        return init_review(review_dir, manifest, force=args.force)

    errors, report = validate_review(review_dir, manifest, args.acknowledge_manual_review)
    report_path = (args.report.resolve() if args.report else review_dir / "validated-report.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if errors:
        print("F47 manual role review gate FAILED:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        print(f"Report: {report_path}", file=sys.stderr)
        return 1
    print(f"F47 manual role review gate PASS: {len(report['checks'])} checks across 7 roles")
    print(f"Evidence files: {len(report['evidence_sha256'])}")
    print(f"Report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
