#!/usr/bin/env python3
"""Render backlog issue bodies; publish only with --publish (requires gh access)."""
import argparse
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def gh(*args):
    result = subprocess.run(["gh", *args], text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "GitHub command failed")
    return result.stdout.strip()


def render(task, links):
    body = task.get("body")
    if not body:
        scope = task["scope"]
        if isinstance(scope, list):
            scope = "\n".join(f"- {item}" for item in scope)
        acceptance = task["acceptance"]
        if isinstance(acceptance, str):
            acceptance = [acceptance]
        body = (f"## Scope\n\n{scope}\n\n## Acceptance criteria\n\n"
                + "\n".join(f"- [ ] {item}" for item in acceptance)
                + f"\n\n## Assignment\n\nSuggested agent: {task['owner']}."
                + f"\n\nStage: {task['stage']}\n\nHardware: {task.get('hardware', 'None')}.")
    dependencies = task.get("depends_on", [])
    dependency_text = "\n".join(f"- {links.get(item, item)}" for item in dependencies) or "None."
    return (body.rstrip() + "\n\n## Dependencies\n\n" + dependency_text
            + f"\n\n<!-- soundhub-task:{task['id']} -->\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true", help="Create/update GitHub issues; default only renders local Markdown")
    parser.add_argument("--repo", default="danilonumeroso/soundhub")
    parser.add_argument("--input", type=Path, default=ROOT / "docs/implementation-tasks.json")
    args = parser.parse_args()
    data = json.loads(args.input.read_text())
    tasks = data["tasks"] if isinstance(data, dict) else data
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("Task source must contain a nonempty tasks list")
    for task in tasks:
        if not isinstance(task, dict):
            raise ValueError("Each task must be an object")
        for field in ("id", "title", "owner", "stage"):
            if not isinstance(task.get(field), str) or not task[field].strip():
                raise ValueError(f"Task requires nonempty text field: {field}")
        dependencies = task.get("depends_on", [])
        if not isinstance(dependencies, list) or any(not isinstance(item, str) for item in dependencies):
            raise ValueError(f"Invalid depends_on list for {task['id']}")
        if not task.get("body") and (not task.get("scope") or not task.get("acceptance")):
            raise ValueError(f"Task requires scope and acceptance: {task['id']}")
    ids = [task["id"] for task in tasks]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate task IDs")
    for task in tasks:
        if not re.fullmatch(r"SH-\d{3}", task["id"]):
            raise ValueError(f"Invalid task ID: {task['id']}")
        missing = set(task.get("depends_on", [])) - set(ids)
        if missing:
            raise ValueError(f"Unknown dependencies for {task['id']}: {sorted(missing)}")
    by_id = {task["id"]: task for task in tasks}
    visiting, visited = set(), set()
    def visit(identifier):
        if identifier in visiting:
            raise ValueError(f"Dependency cycle involving {identifier}")
        if identifier in visited:
            return
        visiting.add(identifier)
        for dependency in by_id[identifier].get("depends_on", []):
            visit(dependency)
        visiting.remove(identifier)
        visited.add(identifier)
    for identifier in ids:
        visit(identifier)
    output = ROOT / "docs/github-issues"
    output.mkdir(parents=True, exist_ok=True)
    link_path = output / "issue-links.json"
    links = json.loads(link_path.read_text()) if link_path.exists() else {}
    for task in tasks:
        (output / f"{task['id']}.md").write_text(render(task, links))
    print(f"Rendered {len(tasks)} issue bodies in {output.relative_to(ROOT)}")
    if not args.publish:
        print("Dry run: no network calls or GitHub changes. Use --publish to create issues.")
        return
    gh("auth", "status")
    gh("repo", "view", args.repo, "--json", "nameWithOwner")
    pages = json.loads(gh("api", "--paginate", "--slurp", f"repos/{args.repo}/issues?state=all&per_page=100"))
    existing = {}
    for page in pages:
        for issue in page:
            if "pull_request" in issue:
                continue
            match = re.match(r"^(SH-\d{3})(?:\s|:|$)", issue["title"])
            if not match:
                continue
            identifier = match.group(1)
            if identifier in existing:
                raise ValueError(f"Duplicate existing GitHub issue ID: {identifier}; resolve before publishing")
            existing[identifier] = issue
            links[identifier] = issue["html_url"]
    # Preserve all existing issues; update only those marked as managed by this script.
    for task in tasks:
        identifier = task["id"]
        if identifier in existing:
            continue
        path = output / f"{identifier}.md"
        url = gh("issue", "create", "--repo", args.repo, "--title", f"{identifier} — {task['title']}", "--body-file", str(path))
        links[identifier] = url
        existing[identifier] = {"html_url": url, "body": f"<!-- soundhub-task:{identifier} -->"}
        print(f"Created {identifier}: {url}")
    for task in tasks:
        identifier = task["id"]
        path = output / f"{identifier}.md"
        path.write_text(render(task, links))
        issue = existing[identifier]
        if f"<!-- soundhub-task:{identifier} -->" not in (issue.get("body") or ""):
            print(f"Preserved existing unmanaged issue {identifier}: {links[identifier]}")
            continue
        if issue.get("body", "").strip() != path.read_text().strip():
            gh("issue", "edit", links[identifier], "--repo", args.repo, "--body-file", str(path))
        print(f"Ready {identifier}: {links[identifier]}")
    (output / "issue-links.json").write_text(json.dumps(links, indent=2) + "\n")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, KeyError, OSError) as error:
        raise SystemExit(str(error)) from error
