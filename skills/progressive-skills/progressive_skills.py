#!/usr/bin/env python3
"""Progressive skills: download large skill sets on demand, search and list
them locally, and print the exact next command for the calling agent."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

DESC_LIMIT = 200
PAGE_SIZE = 50
PROG = "progressive_skills.py"  # messages tell the agent how to rerun it


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(1)


def truncate(desc):
    return desc if len(desc) <= DESC_LIMIT else desc[: DESC_LIMIT - 3].rstrip() + "..."


def parse_frontmatter(path):
    """name/description/source from a leading --- block; no YAML dependency."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    fields = {}
    for line in text[3:end].splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            try:
                value = json.loads(value)
            except ValueError:
                value = value.strip('"')
        fields[key.strip().lower()] = value
    return fields


def roots(include_home):
    """Search roots in order: this project's .progressive-skills, then home."""
    out = [Path.cwd() / ".progressive-skills"]
    if include_home:
        home = Path.home() / ".progressive-skills"
        if home.resolve() != out[0].resolve():
            out.append(home)
    return out


def iter_sets(root_list):
    for root in root_list:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            marker = child / "SKILL_SET.md"
            if child.is_dir() and marker.is_file():
                meta = parse_frontmatter(marker)
                yield {
                    "name": meta.get("name") or child.name,
                    "description": meta.get("description", ""),
                    "path": child,
                    "home": root == root_list[-1] and len(root_list) > 1,
                }


def find_set(name, include_home):
    for s in iter_sets(roots(include_home)):
        if s["name"] == name or s["path"].name == name:
            return s
    return None


def list_cmd(set_name, query=None, exclude=None, offset=None, include_home=False):
    parts = [PROG, "list", set_name]
    if query:
        parts.append(f'"{query}"')
    if exclude:
        parts += ["--exclude", f'"{exclude}"']
    if offset:
        parts += ["--offset", str(offset)]
    if include_home:
        parts.append("--include-home")
    return " ".join(parts)


# ---------------- search ----------------

def cmd_search(args):
    root_list = roots(args.include_home)
    q = args.query.lower()
    hits = [
        s
        for s in iter_sets(root_list)
        if q in s["name"].lower() or q in s["description"].lower()
    ]
    if hits:
        print(f'Found {len(hits)} skill set(s) matching "{args.query}":')
        for s in hits:
            where = " (home)" if s["home"] else ""
            print(f'`{s["name"]}`: {truncate(s["description"])}')
            print(f'Location: {s["path"]}{where}')
        print(
            "Next: "
            + list_cmd(hits[0]["name"], include_home=args.include_home)
            + ' — add a keyword from your original task to filter a large '
            "list, e.g. "
            + list_cmd(hits[0]["name"], "<keyword-from-your-task>", include_home=args.include_home)
            + ", and --exclude <keyword> to drop matches."
        )
        return
    searched = ", ".join(str(r) for r in root_list)
    if not any(r.is_dir() for r in root_list):
        print(f'No skill sets downloaded yet: "{args.query}" matched nothing.')
        print(f"Searched: {searched} (none of these directories exist yet)")
    else:
        counts = ", ".join(
            f"{r}: {sum(1 for _ in iter_sets([r]))} set(s)" for r in root_list
        )
        print(f'No skill set matches "{args.query}".')
        print(f"Searched: {counts}")
    print("Next, in order:")
    print(
        f'1. If the set was downloaded under another project, cd to that '
        f'project first, then rerun: {PROG} search "{args.query}"'
    )
    if not args.include_home:
        print(
            f'2. To also search ~/.progressive-skills/: '
            f'{PROG} search "{args.query}" --include-home'
        )
    print(
        '3. If you have this set\'s git URL, confirm it with the user, then '
        f'run: {PROG} add <git-url> --desc "<one sentence: what the set '
        'covers and when to reach for it>"'
    )


# ---------------- add ----------------

def normalized_source(url):
    """Source identity for comparison: ignore trailing / and .git, case."""
    u = url.strip().rstrip("/")
    if u.lower().endswith(".git"):
        u = u[:-4].rstrip("/")
    if "://" in u or ("@" in u and ":" in u):  # https and ssh forms of one repo
        owner, repo = url_owner_repo(u)
        return f"{owner}/{repo}".lower()
    return u.lower()


def url_owner_repo(url):
    """(owner, repo) from an https/ssh/git URL or a local path."""
    u = url.strip().rstrip("/")
    if "://" in u:
        parts = [p for p in urlparse(u).path.split("/") if p]
    elif "@" in u and ":" in u:  # git@host:owner/repo
        parts = [p for p in u.split(":", 1)[1].split("/") if p]
    else:  # local path
        parts = [p for p in u.split("/") if p and p != "."]
    if not parts:
        return "", ""
    repo = parts[-1]
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    return (parts[-2] if len(parts) >= 2 else ""), repo


def candidate_names(url, explicit):
    """Names to try, best first. Generic skill(s) repos are always
    namespaced owner_repo; others fall back to owner_repo on collision."""
    if explicit:
        return [explicit]
    owner, repo = url_owner_repo(url)
    if not repo:
        return []
    namespaced = f"{owner}_{repo}" if owner else repo
    if repo.lower() in {"skill", "skills"}:
        return [namespaced]
    return [repo] if namespaced == repo else [repo, namespaced]


def existing_source(target):
    marker = target / "SKILL_SET.md"
    return parse_frontmatter(marker).get("source") or None if marker.is_file() else None


def add_rerun(url, desc=None, set_name=None, force=False):
    cmd = f'{PROG} add {url} --desc "{desc or "<one sentence>"}"'
    if set_name:
        cmd += f' --name "{set_name}"'
    return cmd + (" --force" if force else "")


def choose_target(root, url, explicit, force):
    """Pick the storage name before any downloading, from local metadata:
    first free candidate wins; a same-source hit stops and asks (fail),
    a different-source hit falls through to the namespaced candidate."""
    candidates = candidate_names(url, explicit)
    if not candidates:
        fail(f"Error: cannot derive a set name from URL: {url}\n"
             f'Next: rerun with --name "<set-name>" to choose one.')
    taken = []
    for cand in candidates:
        target = root / cand
        if not target.exists():
            return cand, target
        src = existing_source(target)
        if src and normalized_source(src) == normalized_source(url):
            if force:
                return cand, target
            fail(
                f"Error: skill set `{cand}` is already stored from this "
                f"same source at {target}.\nSource: {src}\n"
                "Ask the user: use it as-is, or update it to the current "
                "upstream?\n"
                f"Next: {list_cmd(cand)} — or, to update after the user "
                f"confirms, rerun: "
                + add_rerun(url, set_name=explicit, force=True)
            )
        taken.append((cand, target, src))
    lines = [
        "Error: every candidate name for this URL is already taken by a "
        "different source:",
    ] + [
        f"- `{c}` at {t} (source: {s or 'unknown — no SKILL_SET.md metadata'})"
        for c, t, s in taken
    ]
    lines.append(
        "Ask the user for a name for this set, then rerun:\n"
        f"Next: {add_rerun(url, set_name='<unused-name>')}"
    )
    fail("\n".join(lines))


def cmd_add(args):
    if not args.desc:
        fail(
            "Error: --desc is required; there is no fallback description.\n"
            "Write one sentence from the user's words or the repo they "
            "pointed to: what the set covers and when to reach for it.\n"
            f"Next: {add_rerun(args.url, set_name=args.set_name)}"
        )
    if args.set_name and not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]*", args.set_name
    ):
        fail(
            f"Error: invalid --name \"{args.set_name}\".\n"
            "A set name starts with a letter or digit and then contains "
            "only letters, digits, -, _ or . (no paths).\n"
            f"Next: {add_rerun(args.url, args.desc, '<set-name>')}"
        )
    if not shutil.which("git"):
        fail(
            "Error: git not found on PATH; cannot download skill sets.\n"
            f"Next: install git, then rerun: "
            + add_rerun(args.url, args.desc, args.set_name)
        )
    root = Path.cwd() / ".progressive-skills"
    name, target = choose_target(root, args.url, args.set_name, args.force)
    tmp = Path(tempfile.mkdtemp(prefix="progressive-skills-"))
    staging = None
    try:
        clone = tmp / "clone"
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", args.url, str(clone)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            tail = "\n".join((proc.stderr or proc.stdout).splitlines()[-5:])
            fail(
                f"Error: git clone failed for {args.url}:\n{tail}\n"
                "Next: check the URL with the user; do not retry the same "
                "URL unchanged."
            )
        skill_dirs = sorted(
            p.parent
            for p in clone.rglob("SKILL.md")
            if ".git" not in p.relative_to(clone).parts
        )
        if not skill_dirs:
            fail(
                f"Error: no SKILL.md found anywhere in {args.url}.\n"
                "Next: confirm with the user that this URL points at a "
                "skill set (layout: skills/<name>/SKILL.md)."
            )
        root.mkdir(parents=True, exist_ok=True)
        staging = root / f".staging-{name}-{os.getpid()}"
        staging.mkdir()
        for d in skill_dirs:
            dest = staging / d.name
            if dest.exists():
                fail(
                    f"Error: duplicate skill name `{d.name}` in this repo; "
                    "cannot extract unambiguously.\n"
                    "Next: tell the user; download this set manually."
                )
            shutil.copytree(d, dest)
        (staging / "SKILL_SET.md").write_text(
            "---\n"
            f"name: {name}\n"
            f"description: {json.dumps(args.desc)}\n"
            f"source: {args.url}\n"
            "---\n",
            encoding="utf-8",
        )
        if target.exists():
            shutil.rmtree(target)
        staging.rename(target)
        staging = None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
    print(f"Added `{name}` ({len(skill_dirs)} skill(s)) from {args.url}")
    print(f"Location: {target}")
    print(
        "Next: "
        + list_cmd(name)
        + ' — add a keyword from your original task to filter a large list.'
    )


# ---------------- list ----------------

def cmd_list(args):
    found = find_set(args.set_name, args.include_home)
    if not found:
        home = find_set(args.set_name, True)
        searched = ", ".join(str(r) for r in roots(args.include_home))
        available = sorted(s["name"] for s in iter_sets(roots(args.include_home)))
        lines = [
            f'No skill set named "{args.set_name}".',
            f"Searched: {searched}",
        ]
        if available:
            lines.append(f"Downloaded here: {', '.join(available)}")
        if home and not args.include_home:
            lines.append(
                f"`{args.set_name}` exists in ~/.progressive-skills. "
                f"Next: {list_cmd(args.set_name, args.query, args.exclude, args.offset, include_home=True)}"
            )
        lines.append(
            f'Next: {PROG} search "{args.set_name}"'
            + (" --include-home" if not args.include_home else "")
            + " — fuzzy search tolerates a misremembered name; "
            "if the set was downloaded under another project, cd there first."
        )
        print("\n".join(lines))
        return

    set_path = found["path"]
    skills = []
    for child in sorted(set_path.iterdir()):
        skill_md = child / "SKILL.md"
        if child.is_dir() and skill_md.is_file():
            meta = parse_frontmatter(skill_md)
            skills.append(
                {
                    "dir": child.name,
                    "name": meta.get("name") or child.name,
                    "description": meta.get("description", ""),
                    "path": skill_md,
                }
            )
    total = len(skills)
    shown = skills
    if args.query:
        q = args.query.lower()
        shown = [
            s
            for s in shown
            if q in s["name"].lower()
            or q in s["dir"].lower()
            or q in s["description"].lower()
        ]
    if args.exclude:
        x = args.exclude.lower()
        shown = [
            s
            for s in shown
            if x not in s["name"].lower() and x not in s["description"].lower()
        ]

    if not shown:
        print(
            f"No skill in `{args.set_name}` matches "
            f'query="{args.query or ""}" exclude="{args.exclude or ""}" '
            f"({total} skill(s) in the set)."
        )
        print(
            "Next: drop the filter — "
            + list_cmd(args.set_name, include_home=args.include_home)
            + " — or retry with a shorter keyword from the skill name or "
            "description."
        )
        return

    offset = args.offset or 0
    if offset >= len(shown):
        last = max(0, len(shown) - PAGE_SIZE)
        print(
            f"Offset {offset} is past the {len(shown)} matching skill(s) "
            f"(1-{len(shown)})."
        )
        print(
            "Next: the last page is at "
            + list_cmd(args.set_name, args.query, args.exclude, last or None, args.include_home)
            + "; drop --offset to start from the first page."
        )
        return
    page = shown[offset : offset + PAGE_SIZE]
    print(f"The following skills are in `{set_path}`:")
    for s in page:
        print(f'`{s["name"]}`: {truncate(s["description"])} — {s["path"]}')
    end = offset + len(page)
    parts = []
    if end < len(shown):
        parts.append(
            f"Showing {offset + 1}-{end} of {len(shown)} matching skill(s) "
            f"({total} in the set). If the skill you need is not above, "
            "see the next page: "
            + list_cmd(args.set_name, args.query, args.exclude, end, args.include_home)
        )
    parts.append(
        "Next: based on your original task, pick the skill you need and "
        f"read its SKILL.md now — its full path is after the {chr(34)}—{chr(34)} "
        f"above, i.e. {set_path}/<skill-name>/SKILL.md. Use your file "
        "reader on that path and follow that skill."
    )
    print("\n".join(parts))


def main():
    p = argparse.ArgumentParser(
        prog=PROG, description="Download, search and list progressive skill sets."
    )
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("search", help="fuzzy-search downloaded skill sets")
    s.add_argument("query")
    s.add_argument("--include-home", action="store_true",
                   help="also search ~/.progressive-skills/")
    s.set_defaults(fn=cmd_search)

    a = sub.add_parser("add", help="clone a skill set into ./.progressive-skills/")
    a.add_argument("url")
    a.add_argument("--desc", help="required: one sentence describing the set")
    a.add_argument("--name", dest="set_name",
                   help="store under this set name instead of deriving one "
                        "(auto: owner_repo for skill/skills repos, and as "
                        "fallback when the repo name is taken by another source)")
    a.add_argument("--force", action="store_true",
                   help="update/replace the existing set from the same source URL")
    a.set_defaults(fn=cmd_add)

    l = sub.add_parser("list", help="list skills in a downloaded set")
    l.add_argument("set_name")
    l.add_argument("query", nargs="?", help="optional keyword filter")
    l.add_argument("--exclude", help="drop skills matching this keyword")
    l.add_argument("--offset", type=int, default=0, help="pagination offset")
    l.add_argument("--include-home", action="store_true",
                   help="also look in ~/.progressive-skills/")
    l.set_defaults(fn=cmd_list)

    args = p.parse_args()
    if getattr(args, "offset", 0) and args.offset < 0:
        fail("Error: --offset must be >= 0.")
    args.fn(args)


if __name__ == "__main__":
    main()
