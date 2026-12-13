"""Read-only git and GitHub tools for the coding agent, as an MCP server limited to lurker's repos.

Uses this machine's `gh` login, which the agent itself never sees. Every command is fixed here; the agent
only fills in checked values. Started by the agent backend: python -m lurker.repo_tools CONFIG
"""
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from lurker.config import Config, load_config
from lurker.repos import RepoStore, is_excluded, mask_secrets

MAX_CHARS = 30_000
TIMEOUT_S = 25

mcp = MCPServer("repo", log_level="ERROR")
config: Config

Repo = Annotated[str, Field(description="Repo name, as listed in <repos>")]
Limit = Annotated[int, Field(ge=1, le=50)]


# --- helpers ---

def _path(repo: str) -> Path:
    # read again on every call, so repos added or removed during the call count
    repos = RepoStore(config.repos_file, config.projects_dir).available()
    if repo not in repos:
        raise ValueError(f"no access to {repo!r}; available: {', '.join(repos) or 'none'}")
    return repos[repo]


def _run(cmd: list[str], cwd: Path, stdin: str | None = None, ok: tuple[int, ...] = (0,)) -> str:
    r = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S)
    if r.returncode not in ok:
        raise ValueError(r.stderr.strip()[:500] or f"{cmd[0]} failed")
    return r.stdout


def _git(path: Path, *args: str, **kw) -> str:
    return _run(["git", "--no-pager", *args], path, **kw)


def _gh(path: Path, *args: str) -> str:
    return _run(["gh", *args], path)


def _slug(path: Path) -> str:
    url = _git(path, "remote", "get-url", "origin").strip()
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url)
    if not m:
        raise ValueError("this repo's origin isn't on GitHub, so only the local git tools work")
    return m[1]


def _ref(ref: str) -> str:
    if not re.fullmatch(r"[\w@][\w./@{}^~-]*", ref) or ".." in ref:
        raise ValueError(f"invalid branch or commit: {ref!r}")
    return ref


def _file(path: str) -> str:
    if path.startswith(("/", "-", ":")) or ".." in Path(path).parts or is_excluded(path, config.exclude):
        raise ValueError(f"no access to {path!r}; use a path relative to the repo, without its name")
    return path


def _clean(text: str) -> str:
    text = mask_secrets(text.encode()).decode(errors="replace").strip()
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + "\n[cut: too long]"


def filter_diff(diff: str, path: Path) -> str:
    """Drop files the agent may not see: excluded ones, and ones git ignores now but didn't then."""
    head, *files = re.split(r"(?m)^(?=diff --(?:git|cc|combined) )", diff)
    names = []
    for f in files:
        found = set(re.findall(r"(?m)^(?:--- a/|\+\+\+ b/|rename from |rename to )(.+?)\t?$", f.split("\n@@", 1)[0]))
        first = f.split("\n", 1)[0]
        if m := re.match(r"diff --git a/(.+) b/(.+)$", first):
            found |= {m[1], m[2]}
        elif m := re.match(r"diff --(?:cc|combined) (.+)$", first):
            found.add(m[1])
        names.append(found)
    every = sorted(set().union(*names)) if names else []
    ignored = set(_git(path, "check-ignore", "--no-index", "-z", "--stdin", stdin="\0".join(every),
                       ok=(0, 1)).split("\0")) if every else set()
    kept, hidden = [head], 0
    for f, found in zip(files, names):
        # quoted names have unusual characters; hide them rather than parse them
        if not found or '"' in f.split("\n", 1)[0] or any(is_excluded(n, config.exclude) or n in ignored for n in found):
            hidden += 1
        else:
            kept.append(f)
    return "".join(kept) + (f"\n[{hidden} file(s) hidden]" if hidden else "")


def _who(item: dict) -> str:
    people = ", ".join(a["login"] for a in item.get("assignees") or [])
    return f"by {item['author']['login']}" + (f", assigned to {people}" if people else ", unassigned")


# --- tools ---

@mcp.tool()
def overview(repo: Repo) -> str:
    """What's going on and who's working on what: how far the local copy is behind GitHub, recently active
    branches, open pull requests, and open issues. Start here for broad questions."""
    path = _path(repo)
    branch = _git(path, "rev-parse", "--abbrev-ref", "HEAD").strip()
    head = _git(path, "rev-parse", "HEAD").strip()
    dirty = len(_git(path, "status", "--porcelain").splitlines())
    out = [f"LOCAL COPY (the files you can read): branch {branch}, last commit "
           + _git(path, "log", "-1", "--format=%h %ad %an: %s", "--date=short").strip()
           + (f", {dirty} uncommitted file(s)" if dirty else "")]
    slug = _slug(path)
    query = """query($owner:String!,$name:String!){repository(owner:$owner,name:$name){
      defaultBranchRef{name target{oid}}
      refs(refPrefix:"refs/heads/",first:100){nodes{name
        target{... on Commit{committedDate messageHeadline author{name}}}}}}}"""
    owner, name = slug.split("/")
    with ThreadPoolExecutor() as pool:
        info = pool.submit(_gh, path, "api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}")
        prs = pool.submit(_pulls, path, slug, "open", "", 20)
        iss = pool.submit(_issues, path, slug, "open", "", 20)
        data = json.loads(info.result())["data"]["repository"]
        main = data["defaultBranchRef"]["name"]
        try:
            cmp = json.loads(_gh(path, "api", "-X", "GET", f"repos/{slug}/compare/{head}...{main}",
                                 "--jq", "{ahead_by,behind_by}"))
            out.append(f"GitHub's {main} has {cmp['ahead_by']} commit(s) the local copy lacks; "
                       f"the local copy has {cmp['behind_by']} that {main} lacks.")
        except ValueError:
            out.append("The local copy's last commit isn't on GitHub yet.")
        out.append("\nRECENTLY ACTIVE BRANCHES ON GITHUB")
        # GitHub can't sort branches by date
        for b in sorted(data["refs"]["nodes"], key=lambda b: b["target"]["committedDate"], reverse=True)[:12]:
            t = b["target"]
            out.append(f"{t['committedDate'][:10]} {b['name']} ({t['author']['name']}): {t['messageHeadline']}")
        out += ["\nOPEN PULL REQUESTS", prs.result(), "\nOPEN ISSUES", iss.result()]
    return _clean("\n".join(out))


def _pulls(path: Path, slug: str, state: str, search: str, limit: int) -> str:
    items = json.loads(_gh(path, "pr", "list", f"--repo={slug}", f"--state={state}", f"--limit={limit}", f"--search={search}",
                           "--json=number,title,state,isDraft,author,assignees,headRefName,updatedAt,reviewDecision"))
    return "\n".join(
        f"#{p['number']} {'DRAFT' if p['isDraft'] else p['state']} {p['title']} ({_who(p)}; branch {p['headRefName']}; "
        f"updated {p['updatedAt'][:10]}{'; ' + p['reviewDecision'] if p['reviewDecision'] else ''})" for p in items) or "none"


def _issues(path: Path, slug: str, state: str, search: str, limit: int) -> str:
    items = json.loads(_gh(path, "issue", "list", f"--repo={slug}", f"--state={state}", f"--limit={limit}", f"--search={search}",
                           "--json=number,title,state,author,assignees,labels,updatedAt"))
    return "\n".join(
        f"#{i['number']} {i['state']} {i['title']} ({_who(i)}; updated {i['updatedAt'][:10]}"
        f"{'; ' + ', '.join(x['name'] for x in i['labels']) if i['labels'] else ''})" for i in items) or "none"


@mcp.tool()
def pull_requests(repo: Repo, state: Literal["open", "closed", "merged", "all"] = "open", search: str = "",
                  limit: Limit = 20) -> str:
    """List pull requests on GitHub, newest first. search takes GitHub syntax, such as author:bob or a keyword."""
    path = _path(repo)
    return _clean(_pulls(path, _slug(path), state, search, limit))


@mcp.tool()
def issues(repo: Repo, state: Literal["open", "closed", "all"] = "open", search: str = "", limit: Limit = 20) -> str:
    """List issues on GitHub, newest first. search takes GitHub syntax, such as assignee:bob or a keyword."""
    path = _path(repo)
    return _clean(_issues(path, _slug(path), state, search, limit))


@mcp.tool()
def pull_request(repo: Repo, number: int) -> str:
    """One pull request: description, changed files, checks, reviews and comments."""
    path = _path(repo)
    p = json.loads(_gh(path, "pr", "view", str(number), f"--repo={_slug(path)}",
                       "--json=number,title,state,isDraft,author,assignees,body,createdAt,mergedAt,mergedBy,headRefName,"
                       "baseRefName,files,reviews,comments,statusCheckRollup,mergeable,reviewDecision"))
    checks = [f"{c.get('name') or c.get('context')}: {c.get('conclusion') or c.get('state') or c.get('status')}"
              for c in p["statusCheckRollup"] or []]
    out = [f"#{p['number']} {'DRAFT' if p['isDraft'] else p['state']} {p['title']} ({_who(p)})",
           f"{p['headRefName']} -> {p['baseRefName']}, opened {p['createdAt'][:10]}"
           + (f", merged {p['mergedAt'][:10]} by {p['mergedBy']['login']}" if p["mergedAt"] else f", {p['mergeable']}"),
           f"review: {p['reviewDecision'] or 'none'}; checks: {', '.join(checks) or 'none'}",
           "\nFILES", *(f"{f['path']} +{f['additions']} -{f['deletions']}" for f in p["files"]),
           "\nDESCRIPTION", p["body"] or "(empty)", "\nREVIEWS AND COMMENTS"]
    out += [f"[{r['author']['login']}, {r['state']}] {r['body']}" for r in p["reviews"] if r["body"] or r["state"] != "COMMENTED"]
    out += [f"[{c['author']['login']}] {c['body']}" for c in p["comments"]]
    return _clean("\n".join(out))


@mcp.tool()
def pull_request_diff(repo: Repo, number: int) -> str:
    """The code changes in a pull request."""
    path = _path(repo)
    return _clean(filter_diff(_gh(path, "pr", "diff", str(number), f"--repo={_slug(path)}", "--color=never"), path))


@mcp.tool()
def issue(repo: Repo, number: int) -> str:
    """One issue with its description and comments."""
    path = _path(repo)
    i = json.loads(_gh(path, "issue", "view", str(number), f"--repo={_slug(path)}",
                       "--json=number,title,state,author,assignees,body,comments,createdAt,closedAt"))
    return _clean("\n".join([f"#{i['number']} {i['state']} {i['title']} ({_who(i)}), opened {i['createdAt'][:10]}",
                             i["body"] or "(empty)", "\nCOMMENTS",
                             *(f"[{c['author']['login']}] {c['body']}" for c in i["comments"])]))


@mcp.tool()
def github_commits(repo: Repo, branch: str = "", author: str = "", file: str = "", limit: Limit = 20) -> str:
    """Recent commits on GitHub: the truth about what's been pushed or merged. Defaults to the main branch.
    author is a GitHub username."""
    path = _path(repo)
    args = ["api", "-X", "GET", f"repos/{_slug(path)}/commits", "-f", f"per_page={limit}"]
    args += ["-f", f"sha={_ref(branch)}"] if branch else []
    args += ["-f", f"author={author}"] if author else []
    args += ["-f", f"path={_file(file)}"] if file else []
    return _clean("\n".join(f"{c['sha'][:8]} {c['commit']['author']['date'][:16]} {c['commit']['author']['name']}: "
                            + c["commit"]["message"].split("\n")[0] for c in json.loads(_gh(path, *args))) or "none")


@mcp.tool()
def local_commits(repo: Repo, ref: str = "HEAD", file: str = "", search: str = "", limit: Limit = 20) -> str:
    """Commits in the local clone, including unpushed ones. May be behind GitHub. search finds commits whose
    changes added or removed that exact text."""
    args = [f"--max-count={limit}", "--date=short", "--format=%h %ad %an: %s"]
    if search:
        args.append(f"-S{search}")
    return _clean(_git(_path(repo), "log", *args, _ref(ref), "--", *([_file(file)] if file else [])) or "none")


@mcp.tool()
def show_commit(repo: Repo, commit: str) -> str:
    """A commit's message and code changes, from the local clone or else from GitHub."""
    path, commit = _path(repo), _ref(commit)
    try:
        text = _git(path, "show", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/",
                    "--date=iso", "--format=%H%n%an, %ad%n%n%B", "--patch", f"{commit}^{{commit}}", "--")
    except ValueError:
        c = json.loads(_gh(path, "api", "-X", "GET", f"repos/{_slug(path)}/commits/{commit}"))
        text = f"{c['sha']}\n{c['commit']['author']['name']}, {c['commit']['author']['date']}\n\n{c['commit']['message']}\n"
        text += "".join(f"diff --git a/{f.get('previous_filename', f['filename'])} b/{f['filename']}\n{f.get('patch', '')}\n"
                        for f in c["files"])
    return _clean(filter_diff(text, path))


@mcp.tool()
def blame(repo: Repo, file: str, start: Annotated[int, Field(ge=1)], end: Annotated[int, Field(ge=1)]) -> str:
    """Who last changed each line of a file, and when. Line numbers match the files you can read."""
    path = _path(repo)
    return _clean(_git(path, "blame", "--date=short", f"-L{start},{min(end, start + 200)}", "--", _file(file)))


if __name__ == "__main__":
    config = load_config(sys.argv[1])
    mcp.run()
