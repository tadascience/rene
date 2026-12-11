"""A repository's contribution policies, gathered for the reviewer.

The reviewer decides whether a repository declines AI reviews from its
policies. Many repositories only point to policies kept elsewhere:
xeus-r's CONTRIBUTING.md links to Jupyter's governance and contributor
documentation. The review session cannot reach them, so they are
gathered here, before the session:

1. the repository's own policy files, on the base branch: CONTRIBUTING,
   CODE_OF_CONDUCT, GOVERNANCE, and any AI policy, at the root, in
   `.github/`, `docs/` and `conduct/`;
2. the same files in the owner's `.github` repository, which GitHub
   uses for repositories that have none of their own;
3. the documents those files link to, one level deep: GitHub files and
   repositories through the API, other pages over HTTPS, as text.

Only public material is read. Everything gathered, and every link that
could not be read, is listed in `context/policies/README.md`.
"""

import json
import posixpath
import re
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser

from rene import github
from rene.shell import CommandError

POLICY_NAME = re.compile(
    r"^(contributing|code[_-]of[_-]conduct|governance|ai[_-]?(policy|usage|use)?)(\.(md|rst|txt|markdown))?$",
    re.IGNORECASE,
)
POLICY_DIRS = ["", ".github", "docs", "conduct"]
MAX_DOCUMENTS = 15
MAX_CHARACTERS = 100_000  # per document
SKIPPED_HOSTS = ("img.shields.io", "badge.fury.io", "codecov.io", "mybinder.org")

LINK = re.compile(r"\[[^\]]*\]\((https?://[^)\s]+)\)|<(https?://[^>\s]+)>|(?<![(<])(https?://[^\s)>\]]+)")
GITHUB_FILE = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+)/blob/([^/]+)/(.+)$")
GITHUB_REPOSITORY = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/tree/([^/]+))?/?$")

HttpGet = Callable[[str], tuple[str, str]]  # url -> (content type, text)


@dataclass
class Document:
    source: str  # where it comes from: owner/repo:path, or a URL
    text: str


@dataclass
class Gathered:
    documents: list[Document]
    unread: list[tuple[str, str]]  # (link, why)


# Reading GitHub.


def _not_found(error: CommandError) -> bool:
    return "404" in str(error) or "Not Found" in str(error)


def _contents(repository: str, path: str, ref: str | None, gh: github.GhRunner, raw: bool) -> str | None:
    query = f"?ref={ref}" if ref else ""
    args = ["api", f"repos/{repository}/contents/{path}{query}"]
    if raw:
        args += ["-H", "Accept: application/vnd.github.raw"]
    try:
        return gh(args, None)
    except CommandError as error:
        if _not_found(error):
            return None
        raise


MOVED_PAGE = 600  # characters: a file this short that links elsewhere is likely a pointer
RELATIVE_LINK = re.compile(r"\]\((?!https?:|mailto:|#)([^)\s#]+)[^)]*\)")


def github_file(repository: str, path: str, ref: str | None, gh: github.GhRunner) -> list[Document]:
    """A file of a GitHub repository, and, when it is a short pointer such as
    "This page has been moved to ...", the files it points to."""
    text = _contents(repository, path, ref, gh, raw=True)
    if text is None:
        return []
    documents = [Document(f"{repository}:{path}", text[:MAX_CHARACTERS])]
    if len(text) < MOVED_PAGE:
        for target in RELATIVE_LINK.findall(text):
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if not resolved.startswith("..") and resolved != path:
                pointed = _contents(repository, resolved, ref, gh, raw=True)
                if pointed is not None:
                    documents.append(Document(f"{repository}:{resolved}", pointed[:MAX_CHARACTERS]))
    return documents


def policy_files(repository: str, ref: str | None, gh: github.GhRunner) -> list[Document]:
    """The policy files of a repository, at `ref` (default branch if None)."""
    found = []
    for directory in POLICY_DIRS:
        listing = _contents(repository, directory, ref, gh, raw=False)
        if listing is None:
            continue
        entries = json.loads(listing)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if entry.get("type") == "file" and POLICY_NAME.match(entry.get("name", "")):
                found += github_file(repository, entry["path"], ref, gh)
    return found


# Reading the web.


class _Text(HTMLParser):
    """The readable text of an HTML page, without scripts, styles or navigation."""

    SKIP = {"script", "style", "nav", "header", "footer", "noscript", "svg"}
    BLOCK = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "pre"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skipping:
            self.skipping -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data)

    def text(self) -> str:
        lines = (" ".join(line.split()) for line in "".join(self.parts).splitlines())
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def html_to_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    return parser.text()


def http_get(url: str) -> tuple[str, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "rene-review-cli"})
    with urllib.request.urlopen(request, timeout=20) as response:
        kind = response.headers.get_content_type()
        charset = response.headers.get_content_charset() or "utf-8"
        return kind, response.read(2 * MAX_CHARACTERS).decode(charset, errors="replace")


# Following links.


def links(text: str) -> list[str]:
    """The http(s) links of a document, in order, without fragments or duplicates."""
    found = []
    for match in LINK.finditer(text):
        url = next(g for g in match.groups() if g).rstrip(".,;:'\"")
        url = url.split("#")[0]
        if url and url not in found:
            found.append(url)
    return found


def read_link(url: str, gh: github.GhRunner, http: HttpGet) -> list[Document]:
    """The documents behind a link: a GitHub file, a repository's policies, or a page."""
    if m := GITHUB_FILE.match(url):
        owner, repo, ref, path = m.groups()
        # Links often name a branch that was renamed since (master -> main).
        documents = github_file(f"{owner}/{repo}", path, ref, gh) or github_file(f"{owner}/{repo}", path, None, gh)
        if not documents:
            raise LookupError("not found on GitHub (broken link)")
        return documents
    if m := GITHUB_REPOSITORY.match(url):
        owner, repo, ref = m.groups()
        documents = policy_files(f"{owner}/{repo}", ref, gh)
        readme = _contents(f"{owner}/{repo}", "README.md", ref, gh, raw=True)
        if readme is not None:
            documents.insert(0, Document(f"{owner}/{repo}:README.md", readme[:MAX_CHARACTERS]))
        if not documents:
            raise LookupError("no README or policy files")
        return documents
    if url.startswith("https://github.com/"):
        raise LookupError("a GitHub page other than a file or a repository")
    kind, body = http(url)
    if kind not in ("text/html", "text/plain", "text/markdown"):
        raise LookupError(f"not text ({kind})")
    text = html_to_text(body) if kind == "text/html" else body
    return [Document(url, text[:MAX_CHARACTERS])]


def gather(repository: str, base_ref: str, gh: github.GhRunner, http: HttpGet = http_get) -> Gathered:
    owner = repository.split("/")[0]
    documents = policy_files(repository, base_ref, gh)
    if repository != f"{owner}/.github":
        documents += policy_files(f"{owner}/.github", None, gh)

    unread: list[tuple[str, str]] = []
    seen = {d.source for d in documents}
    for url in [u for d in list(documents) for u in links(d.text)]:
        if any(host in url for host in SKIPPED_HOSTS) or url in seen:
            continue
        seen.add(url)
        if len(documents) >= MAX_DOCUMENTS:
            unread.append((url, f"more than {MAX_DOCUMENTS} documents"))
            continue
        try:
            for document in read_link(url, gh, http):
                if document.source not in seen or document.source == url:
                    seen.add(document.source)
                    documents.append(document)
        except (LookupError, CommandError, OSError, ValueError) as error:
            # urllib's 404 says "HTTP Error 404: Not Found": a broken link.
            unread.append((url, str(error) or type(error).__name__))
    return Gathered(documents, unread)


def write(directory, gathered: Gathered) -> None:
    """One file per document, and an index, in `directory`."""
    directory.mkdir(parents=True, exist_ok=True)
    index = [
        "# Policies of the repository\n",
        "Gathered before the session: the repository's policy files, those of "
        "its owner's `.github` repository, and the documents they link to.\n",
    ]
    if not gathered.documents:
        index.append("No policy files were found.\n")
    for number, document in enumerate(gathered.documents, start=1):
        name = f"{number:02d}-" + re.sub(r"[^\w.-]+", "-", document.source).strip("-")[:80] + ".txt"
        (directory / name).write_text(f"Source: {document.source}\n\n{document.text}\n")
        index.append(f"- `{name}`: {document.source}")
    if gathered.unread:
        index.append("\n## Linked, but not read\n")
        index += [f"- {url}: {why}" for url, why in gathered.unread]
    (directory / "README.md").write_text("\n".join(index) + "\n")
