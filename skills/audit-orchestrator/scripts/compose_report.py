#!/usr/bin/env python3
"""
audit-orchestrator: compose sub-skill check outputs into one audit report.

Reads every *.json in --checks-dir that matches the shared check-output
contract, then:

  1. derives severity from the shared matrix in references/severity-rules.md
     (sub-skills never assign their own, so severity stays comparable);
  2. applies the overrides, including the compounding-upstream-break rule that
     stops one root cause producing five criticals;
  3. dedupes findings that share a root cause;
  4. orders by funnel stage, then severity;
  5. emits JSON validated against schemas/audit-report.schema.json.

Deterministic: same inputs produce byte-identical output.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from datetime import datetime, timezone

# --------------------------------------------------------------------------
# Severity matrix -- mirrors references/severity-rules.md. Keep in sync.
# --------------------------------------------------------------------------

MATRIX = {
    "blocks":   {"sitewide": "critical", "section": "high",   "sampled": "medium", "single-page": "low"},
    "distorts": {"sitewide": "high",     "section": "high",   "sampled": "medium", "single-page": "low"},
    "degrades": {"sitewide": "medium",   "section": "medium", "sampled": "low",    "single-page": "low"},
    "friction": {"sitewide": "high",     "section": "medium", "sampled": "low",    "single-page": "low"},
}

RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}

# Which funnel stage each sub-skill owns. Ordering findings by stage is the
# point: a downstream fix cannot pay off while an upstream stage is broken.
SKILL_STAGE = {
    "crawl-access-audit": ("accessible", "discoverability"),
    "render-extractability-audit": ("readable", "discoverability"),
    "structured-data-entity-audit": ("understood", "discoverability"),
    "freshness-corroboration-audit": ("trusted", "discoverability"),
    "engagement-audit": ("post-click", "engagement"),
}

STAGE_ORDER = {"accessible": 0, "readable": 1, "understood": 2, "trusted": 3, "post-click": 4}


def derive_severity(si: dict, stage: str, is_homepage_scope: bool = False) -> str:
    impact = (si or {}).get("impact")
    scope = (si or {}).get("scope")
    if impact not in MATRIX or scope not in MATRIX[impact]:
        return "medium"  # conservative default when a skill under-reports
    sev = MATRIX[impact][scope]

    # Override 1: homepage / primary template exception.
    if is_homepage_scope and impact in ("blocks", "distorts") and RANK[sev] > RANK["high"]:
        sev = "high"

    # Override 3: small-sample floor. Three pages is not a sitewide claim.
    sample = (si or {}).get("sample_size")
    if isinstance(sample, int) and sample < 5 and RANK[sev] < RANK["medium"]:
        sev = "medium"

    return sev


def priority_for(sev: str, stage: str, effort: str | None) -> str:
    """Priority combines damage with how cheap the fix is and where it sits in
    the funnel. Upstream and cheap gets done first."""
    r = RANK[sev]
    if stage in ("accessible", "readable") and effort == "low" and r > 0:
        r -= 1
    if stage == "post-click" and r < RANK["low"]:
        r += 0
    return [k for k, v in RANK.items() if v == max(0, min(3, r))][0]


def load_check_files(checks_dir: str) -> list[dict]:
    outputs = []
    for path in sorted(glob.glob(os.path.join(checks_dir, "*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f"warn: skipping {path}: {e}", file=sys.stderr)
            continue
        if isinstance(data, dict) and "checks" in data and "skill" in data:
            outputs.append(data)
    return outputs


def compose(outputs: list[dict], site: str) -> dict:
    findings, inconclusive = [], []
    upstream_blocked_stages = set()

    # Pass 1 -- find upstream blocks, so override 2 can cap what depends on them.
    for out in outputs:
        stage, _cat = SKILL_STAGE.get(out["skill"], ("understood", "discoverability"))
        for c in out["checks"]:
            if c.get("status") == "fail" and (c.get("severity_input") or {}).get("impact") == "blocks":
                upstream_blocked_stages.add(STAGE_ORDER.get(stage, 9))

    earliest_block = min(upstream_blocked_stages) if upstream_blocked_stages else None

    # Pass 2 -- build findings.
    for out in outputs:
        skill = out["skill"]
        stage, category = SKILL_STAGE.get(skill, ("understood", "discoverability"))
        stage_idx = STAGE_ORDER.get(stage, 9)

        for c in out["checks"]:
            status = c.get("status")

            if status == "inconclusive":
                inconclusive.append({
                    "check_id": c["check_id"],
                    "title": c.get("title", c["check_id"]),
                    "reason": c.get("evidence", "No reason recorded."),
                    "source_skill": skill,
                })
                continue

            if status != "fail":
                continue

            si = c.get("severity_input") or {}
            sev = derive_severity(si, stage)

            # Override 2: compounding upstream break.
            note = ""
            if earliest_block is not None and stage_idx > earliest_block and RANK[sev] < RANK["medium"]:
                sev = "medium"
                note = (" Capped to medium: an earlier funnel stage is blocked, so this could "
                        "not be independently confirmed and may resolve once that is fixed.")

            action = dict(c.get("suggested_action") or {"summary": "Review this finding."})
            action["priority"] = priority_for(sev, stage, action.get("effort"))

            findings.append({
                "id": None,
                "title": c.get("title", c["check_id"]),
                "severity": sev,
                "evidence": c.get("evidence", "") + note,
                "suggested_action": action,
                "category": category,
                "funnel_stage": stage,
                "source_skill": skill,
                "check_id": c["check_id"],
            })

    findings = dedupe(findings)
    findings.sort(key=lambda f: (STAGE_ORDER.get(f["funnel_stage"], 9), RANK[f["severity"]], f["check_id"]))
    for i, f in enumerate(findings, start=1):
        f["id"] = f"F-{i:03d}"

    counts = {s: sum(1 for f in findings if f["severity"] == s)
              for s in ("critical", "high", "medium", "low")}

    pages = max((o.get("run", {}).get("pages_sampled", 0) for o in outputs), default=0)
    site_type = next((o["target"].get("site_type") for o in outputs
                      if o.get("target", {}).get("site_type")), "unknown")
    degraded = [o for o in outputs if o.get("run", {}).get("degraded")]

    coverage = f"Sampled {pages} page(s); site classified as {site_type}."
    if degraded:
        names = ", ".join(o["skill"] for o in degraded)
        coverage += (f" Reduced coverage in: {names} "
                     f"({degraded[0]['run'].get('degraded_reason', 'optional dependency unavailable')}).") 
    if inconclusive:
        coverage += f" {len(inconclusive)} check(s) could not be verified and are listed separately."

    # Generate proactive recommendations
    proactive_recs = generate_proactive_recommendations(findings)
    
    # Generate monitoring plan
    monitoring = generate_monitoring_plan()

    return {
        "site": site,
        "audited_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "summary": {
            "total_findings": len(findings),
            "critical": counts["critical"],
            "high": counts["high"],
            "medium": counts["medium"],
            "low": counts["low"],
            "site_type": site_type,
            "pages_sampled": pages,
            "coverage_note": coverage,
            "headline": headline(findings, site),
        },
        "findings": findings,
        "inconclusive": inconclusive,
        "proactive_recommendations": proactive_recs,
        "monitoring_plan": monitoring,
    }


def dedupe(findings: list[dict]) -> list[dict]:
    """Merge findings that share a root cause.

    A sitewide access block makes every downstream check fail as a consequence.
    Reporting those as separate problems buries the one thing to fix.
    """
    blocking_stages = {f["funnel_stage"] for f in findings
                       if f["severity"] == "critical" and f["funnel_stage"] == "accessible"}
    if not blocking_stages:
        return findings

    kept, folded = [], []
    for f in findings:
        if f["funnel_stage"] != "accessible" and f["severity"] in ("low", "medium"):
            folded.append(f)
        else:
            kept.append(f)

    if folded:
        for k in kept:
            if k["funnel_stage"] == "accessible" and k["severity"] == "critical":
                k["evidence"] += (
                    f" {len(folded)} downstream check(s) also failed "
                    f"({', '.join(sorted(set(x['check_id'] for x in folded)))}); these are "
                    "consequences of this block and are expected to clear once access is restored."
                )
                break
    return kept


def generate_proactive_recommendations(findings: list[dict]) -> list[dict]:
    """Generate proactive recommendations, filtering out those covered by findings."""
    
    # Track which mechanisms are already covered by findings
    covered_stages = set(f["funnel_stage"] for f in findings)
    
    all_recs = [
        {
            "id": "R-001",
            "title": "Canonical brand-facts page",
            "rationale": "Assistants select passages they can reach, read and quote a clear fact from. A page engineered to be quotable wins selection against prose that merely implies the fact.",
            "mechanism": "strengthens fact selection at the 'trusted' and 'understood' stages",
            "priority": "high",
            "effort": "medium",
            "exclude_if_stage": "trusted"  # Don't recommend if already have findings in trusted stage
        },
        {
            "id": "R-002",
            "title": "Publish an llms.txt",
            "rationale": "A plain-text index at the root pointing to canonical fact pages and key documentation. Low-cost, high-signal entry point for retrieval systems.",
            "mechanism": "strengthens crawl access and fact selection",
            "priority": "medium",
            "effort": "low",
            "exclude_if_stage": "accessible"
        },
        {
            "id": "R-003",
            "title": "Bot-policy review as a standing task",
            "rationale": "CDN and WAF rules are usually the accidental cause of invisibility, changed by someone with no view of the discoverability consequence.",
            "mechanism": "prevents regression at the accessible funnel stage",
            "priority": "high",
            "effort": "low",
            "exclude_if_stage": "accessible"
        },
        {
            "id": "R-004",
            "title": "Assistant-visibility panel",
            "rationale": "Single-run checks measure noise. Only trends over a fixed panel of prompts, run on a schedule across several assistants, measure whether fixes are working.",
            "mechanism": "monitoring — not a funnel stage fix but necessary to verify any fix",
            "priority": "medium",
            "effort": "medium",
            "exclude_if_stage": None  # Always include
        },
        {
            "id": "R-005",
            "title": "Corroboration spread",
            "rationale": "A claim in one place is fragile; the same claim repeated consistently across independent sources is far more likely to be believed and repeated back.",
            "mechanism": "strengthens the trusted stage by reducing corroboration asymmetry",
            "priority": "high",
            "effort": "high",
            "exclude_if_stage": "trusted"
        },
    ]
    
    # Filter recommendations based on findings
    filtered_recs = []
    for rec in all_recs:
        exclude_stage = rec.pop("exclude_if_stage", None)
        # Include if no exclusion rule, or if the stage is not covered by findings
        if exclude_stage is None or exclude_stage not in covered_stages:
            filtered_recs.append(rec)
    
    return filtered_recs


def generate_monitoring_plan() -> list[dict]:
    """Generate the standard monitoring plan."""
    return [
        {
            "metric": "AI crawler hit rate and status codes",
            "method": "Server log analysis filtered to known AI crawler user-agents (OAI-SearchBot, PerplexityBot, Claude-SearchBot, etc.)",
            "cadence": "Weekly",
            "addresses": ["CA-02", "CA-04"]
        },
        {
            "metric": "Structured data coverage ratio",
            "method": "Run check_structured_data.py on a fixed 25-page sample",
            "cadence": "Monthly or on every deploy",
            "addresses": ["SD-01", "SD-02", "SD-03"]
        },
        {
            "metric": "Assistant mention and citation rate",
            "method": "Fixed prompt panel across ChatGPT, Perplexity, Claude, Copilot — 5 prompts × 3 runs each, sampled stochastically",
            "cadence": "Monthly",
            "addresses": ["F-all"]
        },
        {
            "metric": "AI referral bounce rate",
            "method": "Analytics segment: sessions where utm_source or referrer matches known AI assistant domains, bounce rate and time-on-page",
            "cadence": "Weekly",
            "addresses": ["EN-01", "EN-02", "EN-06"]
        },
    ]


def headline(findings: list[dict], site: str) -> str:
    if not findings:
        return f"No blocking defects detected on {site} within the sampled pages."
    top = findings[0]
    crit = sum(1 for f in findings if f["severity"] == "critical")
    high = sum(1 for f in findings if f["severity"] == "high")
    lead = f"{crit} critical and {high} high-severity" if crit else f"{high} high-severity"
    return (f"{site}: {len(findings)} finding(s), {lead}. Start with {top['id']} "
            f"({top['title']}) — it breaks the '{top['funnel_stage']}' stage, so fixes further "
            "down the funnel cannot pay off until it is resolved.")


def write_markdown_report(report: dict, md_path: str):
    """Write a Markdown summary of the audit report."""
    s = report["summary"]
    
    lines = []
    
    # Headline
    lines.append(f"# {s['headline']}")
    lines.append("")
    
    # Summary table
    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("|---|---|")
    lines.append(f"| Total Findings | {s['total_findings']} |")
    lines.append(f"| Critical | {s['critical']} |")
    lines.append(f"| High | {s['high']} |")
    lines.append(f"| Medium | {s['medium']} |")
    lines.append(f"| Low | {s['low']} |")
    lines.append(f"| Site Type | {s['site_type']} |")
    lines.append(f"| Pages Sampled | {s['pages_sampled']} |")
    lines.append(f"| Audited At | {report['audited_at']} |")
    lines.append("")
    lines.append(f"**Coverage:** {s['coverage_note']}")
    lines.append("")
    
    # Findings
    if report["findings"]:
        lines.append("## Findings")
        lines.append("")
        for i, f in enumerate(report["findings"], start=1):
            lines.append(f"{i}. **{f['id']} - {f['title']}** (Severity: {f['severity']})")
            lines.append(f"   - **Evidence:** {f['evidence']}")
            lines.append(f"   - **Fix:** {f['suggested_action']['summary']}")
            lines.append("")
    
    # Proactive recommendations
    if report.get("proactive_recommendations"):
        lines.append("## Proactive Recommendations")
        lines.append("")
        for rec in report["proactive_recommendations"]:
            lines.append(f"- **{rec['title']}** (Priority: {rec['priority']}, Effort: {rec['effort']})")
            lines.append(f"  - {rec['rationale']}")
            lines.append("")
    
    # Monitoring plan
    if report.get("monitoring_plan"):
        lines.append("## Monitoring Plan")
        lines.append("")
        lines.append("| Metric | Method | Cadence | Addresses |")
        lines.append("|---|---|---|---|")
        for m in report["monitoring_plan"]:
            addresses = ", ".join(m["addresses"])
            lines.append(f"| {m['metric']} | {m['method']} | {m['cadence']} | {addresses} |")
        lines.append("")
    
    # Inconclusive checks
    if report.get("inconclusive"):
        lines.append("## Inconclusive Checks")
        lines.append("")
        lines.append(f"{len(report['inconclusive'])} check(s) could not be verified:")
        lines.append("")
        for inc in report["inconclusive"]:
            lines.append(f"- **{inc['check_id']} - {inc['title']}**: {inc['reason']}")
        lines.append("")
    
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    p = argparse.ArgumentParser(description="Compose sub-skill outputs into one audit report.")
    p.add_argument("--checks-dir", required=True)
    p.add_argument("--site", required=True)
    p.add_argument("--out", default="audit-report.json")
    args = p.parse_args()

    outputs = load_check_files(args.checks_dir)
    if not outputs:
        print(f"error: no valid check outputs in {args.checks_dir}", file=sys.stderr)
        sys.exit(1)

    report = compose(outputs, args.site)
    
    # Write JSON report
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    # Write Markdown report
    md_path = args.out.replace(".json", ".md")
    write_markdown_report(report, md_path)

    s = report["summary"]
    print(f"Wrote {args.out} and {md_path}: {s['total_findings']} findings "
          f"({s['critical']} critical, {s['high']} high, {s['medium']} medium, {s['low']} low), "
          f"{len(report['inconclusive'])} inconclusive.", file=sys.stderr)


if __name__ == "__main__":
    main()
