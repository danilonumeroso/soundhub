# Publishing the implementation tasks

The task source is [`../implementation-tasks.json`](../implementation-tasks.json). Generated Markdown files preserve the exact English bodies submitted to GitHub. Suggested Sol/Luna ownership is descriptive text, not a GitHub account assignment.

Render and validate locally without network access:

```sh
python3 scripts/publish-implementation-issues.py
```

From a machine with GitHub access and an authenticated `gh` account that can write to the repository, publish the authorized tasks:

```sh
python3 scripts/publish-implementation-issues.py --publish
```

The publisher checks authentication and repository access, lists open and closed issues, and matches stable `SH-NNN` IDs at the start of issue titles. It creates missing issues first, then updates dependencies with actual issue links. It does not create labels, assign accounts, reopen closed issues, or overwrite existing issues without its `soundhub-task` marker. Duplicate IDs stop publication before any creation. Rerunning after interruption reuses existing issues; a saved `issue-links.json` records their URLs after successful completion.

Publication was unavailable in the agent environment because `gh` could not connect to `api.github.com`. No issues were created there, and existing issues could not be inspected.
