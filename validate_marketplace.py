#!/usr/bin/env python3
"""
Validate this marketplace against the agentskills.io spec and the contest rules.

Run before zipping. Stdlib only -- no yaml dependency, since the frontmatter
subset we use is flat and the point is that this runs anywhere.

Spec rules enforced:
  * SKILL.md exists, frontmatter starts at byte 0, delimited by ---
  * only allowed keys: name, description, license, allowed-tools, metadata,
    compatibility  (any other key is a validation error)
  * name: lowercase letters/digits/hyphens, <= 64 chars, no leading/trailing or
    consecutive hyphens, matches the folder name exactly
  * description: 1..1024 chars, no angle brackets
  * manifest declares exactly one entrypoint and every listed path exists
"""

from __future__ import annotations

import json
import os
import re
import sys

ALLOWED_KEYS = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

ROOT = os.path.dirname(os.path.abspath(__file__))
errors: list[str] = []
warnings: list[str] = []


def parse_frontmatter(text: str, where: str):
    """Minimal flat-YAML frontmatter reader. Returns (keys, values-for-scalars)."""
    if not text.startswith("---"):
        errors.append(f"{where}: frontmatter must start at byte 0 with ---")
        return {}, {}
    end = text.find("\n---", 3)
    if end == -1:
        errors.append(f"{where}: frontmatter is not closed with ---")
        return {}, {}

    block = text[3:end]
    keys, scalars, current = {}, {}, None

    for raw in block.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw[0] not in " \t" and ":" in raw:          # top-level key
            key = raw.split(":", 1)[0].strip()
            value = raw.split(":", 1)[1].strip()
            current = key
            keys[key] = True
            if value:
                scalars[key] = value
            else:
                scalars.setdefault(key, "")
        elif current and current in scalars:            # folded continuation
            scalars[current] = (scalars[current] + " " + raw.strip()).strip()
    return keys, scalars


def validate_skill(folder: str):
    where = os.path.relpath(folder, ROOT)
    path = os.path.join(folder, "SKILL.md")

    if not os.path.isfile(path):
        errors.append(f"{where}: missing SKILL.md")
        return None

    text = open(path, encoding="utf-8").read()
    keys, scalars = parse_frontmatter(text, where)

    for required in ("name", "description"):
        if required not in keys:
            errors.append(f"{where}: frontmatter missing required key '{required}'")

    for key in keys:
        if key not in ALLOWED_KEYS:
            errors.append(
                f"{where}: frontmatter key '{key}' is not in the allowed set "
                f"{sorted(ALLOWED_KEYS)} -- this fails spec validation"
            )

    name = scalars.get("name", "")
    if name:
        if not NAME_RE.match(name):
            errors.append(f"{where}: name '{name}' must be lowercase alphanumeric with single hyphens")
        if len(name) > 64:
            errors.append(f"{where}: name exceeds 64 characters")
        if name != os.path.basename(folder):
            errors.append(f"{where}: name '{name}' does not match folder '{os.path.basename(folder)}'")

    desc = scalars.get("description", "")
    if desc:
        if len(desc) > 1024:
            errors.append(f"{where}: description is {len(desc)} chars, limit is 1024")
        if "<" in desc or ">" in desc:
            errors.append(f"{where}: description contains angle brackets, which the spec warns against")
        if len(desc) < 60:
            warnings.append(f"{where}: description is short ({len(desc)} chars); weak triggering")

    body = text[text.find("\n---", 3) + 4:]
    if len(body.strip()) < 200:
        warnings.append(f"{where}: body is very short")
    if len(body.splitlines()) > 500:
        warnings.append(f"{where}: body exceeds 500 lines; move detail into references/")

    return name


def main():
    manifest_path = os.path.join(ROOT, "marketplace.json")
    if not os.path.isfile(manifest_path):
        print("FAIL: marketplace.json not found")
        sys.exit(1)

    try:
        manifest = json.load(open(manifest_path, encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"FAIL: marketplace.json is not valid JSON: {e}")
        sys.exit(1)

    listed = manifest.get("skills", [])
    entrypoints = [s for s in listed if s.get("entrypoint")]
    if len(entrypoints) != 1:
        errors.append(f"manifest declares {len(entrypoints)} entrypoints; the rules require exactly one")

    seen = set()
    for entry in listed:
        folder = os.path.join(ROOT, entry["path"])
        if not os.path.isdir(folder):
            errors.append(f"manifest lists '{entry['path']}' but that directory does not exist")
            continue
        name = validate_skill(folder)
        if name:
            if name in seen:
                errors.append(f"duplicate skill name '{name}'")
            seen.add(name)
        if name and name != entry.get("id"):
            errors.append(f"manifest id '{entry.get('id')}' does not match skill name '{name}'")

    on_disk = {d for d in os.listdir(os.path.join(ROOT, "skills"))
               if os.path.isdir(os.path.join(ROOT, "skills", d))}
    unlisted = on_disk - {os.path.basename(e["path"]) for e in listed}
    for u in sorted(unlisted):
        errors.append(f"skills/{u} exists on disk but is not listed in marketplace.json")

    for schema in manifest.get("schemas", {}).values():
        if not os.path.isfile(os.path.join(ROOT, schema)):
            errors.append(f"manifest references missing schema '{schema}'")

    print(f"Validated {len(listed)} skill(s) in {manifest.get('name')}\n")
    for w in warnings:
        print(f"  warn  {w}")
    for e in errors:
        print(f"  FAIL  {e}")

    if errors:
        print(f"\n{len(errors)} error(s). Not ready to submit.")
        sys.exit(1)
    print(f"\nAll checks passed{f' ({len(warnings)} warning(s))' if warnings else ''}. Ready to zip.")


if __name__ == "__main__":
    main()
