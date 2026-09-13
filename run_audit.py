#!/usr/bin/env python3
"""Run the full marketplace audit against one or more sites.

    python run_audit.py https://example.com https://another.com
    python run_audit.py https://example.com --max-pages 25 --timeout 15
    python run_audit.py https://example.com --site-type ecommerce

crawl-access-audit runs first because it classifies the site type; that
classification is passed to the remaining sub-skills unless --site-type
overrides it.
"""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent

# (skill folder, script name, output file stem) — access must stay first.
SUBSKILLS = [
    ("crawl-access-audit", "check_access.py", "crawl-access"),
    ("render-extractability-audit", "check_render.py", "render-extractability"),
    ("structured-data-entity-audit", "check_structured_data.py", "structured-data"),
    ("freshness-corroboration-audit", "check_freshness.py", "freshness-corroboration"),
    ("engagement-audit", "check_engagement.py", "engagement"),
]


def slugify(url):
    return re.sub(r"[^a-z0-9]+", "-", urlparse(url).netloc.lower()).strip("-") or "site"


def run_script(skill, script, url, site_type, max_pages, timeout, out_path,
               urls_file=None, budget=45.0):
    cmd = [
        sys.executable,
        str(ROOT / "skills" / skill / "scripts" / script),
        "--url", url,
        "--site-type", site_type,
        "--max-pages", str(max_pages),
        "--timeout", str(timeout),
        "--budget", str(round(budget, 1)),
        "--out", str(out_path),
    ]
    if urls_file:
        cmd += ["--urls-file", str(urls_file)]
    # The script stops fetching at --budget and reports over what it got. The
    # subprocess ceiling sits above that purely as a backstop for a hang outside
    # the fetch loop; a skill that hits it produces no output at all, which is
    # strictly worse than a degraded-but-honest result.
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=budget + 30)
    if proc.returncode != 0:
        print(f"    ! {skill} exited {proc.returncode}: {proc.stderr.strip().splitlines()[-1:] or ''}")
        return False
    return True


def audit(url, args):
    slug = slugify(url)
    outdir = Path(args.outdir) / slug
    outdir.mkdir(parents=True, exist_ok=True)

    print(f"\n=== {url} -> {outdir} ===")
    started = time.time()
    site_type = args.site_type or "unknown"
    access_json = outdir / "crawl-access.json"

    for i, (skill, script, stem) in enumerate(SUBSKILLS):
        t0 = time.time()
        out_path = outdir / f"{stem}.json"
        # crawl-access builds the sample; everyone after it consumes the sample.
        urls_file = None if skill == "crawl-access-audit" else access_json
        # Share what is left of the run budget across the skills that have not
        # gone yet, rather than giving each a fixed slice. A fast crawl-access
        # hands its unused seconds to whatever runs after it, so one slow site
        # degrades gradually instead of the last skill in the list absorbing the
        # entire overrun.
        remaining = args.budget - (time.time() - started)
        budget = max(15.0, remaining / (len(SUBSKILLS) - i))
        print(f"  {skill} ...", end=" ", flush=True)
        try:
            ok = run_script(skill, script, url, site_type, args.max_pages,
                            args.timeout, out_path, urls_file, budget)
        except subprocess.TimeoutExpired:
            print("TIMED OUT (skipped)")
            continue
        print(f"{time.time() - t0:.1f}s" if ok else "")

        # crawl-access classifies the site and builds the shared sample; both
        # get reused by every skill downstream.
        if skill == "crawl-access-audit" and access_json.exists():
            run_meta = json.loads(access_json.read_text(encoding="utf-8"))
            if not args.site_type:
                site_type = run_meta["target"]["site_type"]
            n = len(run_meta.get("run", {}).get("sample_urls", []))
            print(f"    site_type = {site_type}, shared sample = {n} page(s)")

    report = outdir / "audit-report.json"
    subprocess.run([
        sys.executable, str(ROOT / "skills" / "audit-orchestrator" / "scripts" / "compose_report.py"),
        "--checks-dir", str(outdir),
        "--site", urlparse(url).netloc,
        "--out", str(report),
    ], check=False)

    elapsed = time.time() - started
    print(f"  total {elapsed:.1f}s" + ("  <-- OVER 5 MIN BUDGET" if elapsed > 300 else ""))

    if report.exists():
        s = json.loads(report.read_text(encoding="utf-8"))["summary"]
        return {"url": url, "site_type": s.get("site_type"), "pages": s.get("pages_sampled"),
                "findings": s.get("total_findings"), "critical": s.get("critical"),
                "high": s.get("high"), "seconds": round(elapsed, 1), "report": str(report)}
    return {"url": url, "site_type": site_type, "pages": "-", "findings": "FAILED",
            "critical": "-", "high": "-", "seconds": round(elapsed, 1), "report": "-"}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("urls", nargs="+")
    p.add_argument("--outdir", default="run")
    p.add_argument("--max-pages", type=int, default=25)
    p.add_argument("--timeout", type=int, default=12)
    p.add_argument("--budget", type=float, default=240.0,
                   help="Total fetch seconds shared by the five sub-skills. Held under "
                        "the 5-minute ceiling with room for report composition.")
    p.add_argument("--site-type", choices=["ecommerce", "editorial", "saas",
                                           "local-business", "brochure", "unknown"],
                   help="Skip auto-classification and force this type.")
    args = p.parse_args()

    results = [audit(u, args) for u in args.urls]

    print("\n" + "=" * 96)
    print(f"{'site':<32} {'type':<15} {'pages':>5} {'find':>5} {'crit':>5} {'high':>5} {'secs':>7}")
    print("-" * 96)
    for r in results:
        print(f"{urlparse(r['url']).netloc:<32} {str(r['site_type']):<15} {str(r['pages']):>5} "
              f"{str(r['findings']):>5} {str(r['critical']):>5} {str(r['high']):>5} {r['seconds']:>7}")
    print("=" * 96)
    for r in results:
        print(f"  {r['report'].replace('.json', '.md')}")


if __name__ == "__main__":
    main()
