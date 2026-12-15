"""Check inline local Markdown links, section references and archive notices offline."""

import re
from functools import cache
from pathlib import Path
from urllib.parse import unquote
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/archive"


def prose(path: Path):
    fenced = False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced:
            yield number, line


@cache
def headings(path: Path) -> set[str]:
    anchors = set()
    for _, line in prose(path):
        if not re.match(r"^#{1,6} ", line):
            continue
        title = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", line.lstrip("# ").strip())
        slug = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
        name = slug
        suffix = 0
        while name in anchors:
            suffix += 1
            name = f"{slug}-{suffix}"
        anchors.add(name)
    return anchors


def check() -> None:
    paths = set(ROOT.glob("*.md"))
    for folder in (".github", "backend", "docs", "scripts", "frontend/app", ".devcontainer"):
        paths.update((ROOT / folder).rglob("*.md"))
    errors = []
    count = 0
    for path in sorted(paths):
        source = path.relative_to(ROOT)
        archived = path.parent == ARCHIVE and path.name != "README.md"
        if archived and "> 历史材料" not in path.read_text(encoding="utf-8")[:200]:
            errors.append(f"{source}: 缺少历史材料标识")
        for number, line in prose(path):
            for link in re.findall(r"\]\(([^ )]+)\)", re.sub(r"`[^`]*`", "", line)):
                url = urlsplit(link)
                if url.scheme or url.netloc:
                    continue
                count += 1
                target = (path.parent / unquote(url.path)).resolve() if url.path else path
                if not target.is_relative_to(ROOT) or not target.exists():
                    errors.append(f"{source}:{number}: 路径不存在 {link}")
                elif url.fragment and target.suffix == ".md" and unquote(url.fragment) not in headings(target):
                    errors.append(f"{source}:{number}: 标题不存在 {link}")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"通过 {len(paths)} 份文档，{count} 处仓库内链接")


if __name__ == "__main__":
    check()
