"""Check inline local Markdown links, section references and archive notices offline."""

import os
import re
import subprocess
from functools import cache
from pathlib import Path
from urllib.parse import unquote
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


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


def documents() -> set[Path]:
    if (ROOT / ".git").exists():
        names = subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.md"],
            cwd=ROOT,
        )
        return {ROOT / name for name in os.fsdecode(names).split("\0") if name and (ROOT / name).is_file()}
    # A source ZIP has no index. Avoid walking dependencies after local installation.
    paths = set()
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") or d in {".github", ".devcontainer"}]
        dirs[:] = [d for d in dirs if d not in {"node_modules", "dist", "venv", "build"}]
        paths.update(Path(folder) / name for name in files if name.endswith(".md"))
    return paths


def check() -> None:
    headings.cache_clear()
    paths = documents()
    docs = ROOT / "docs"
    archive = docs / "archive"
    indexes = {docs / "README.md": set(), archive / "README.md": set()}
    errors = []
    count = 0
    for path in sorted(paths):
        source = path.relative_to(ROOT)
        archived = path.is_relative_to(archive) and path != archive / "README.md"
        if archived and "> 历史材料" not in path.read_text(encoding="utf-8")[:200]:
            errors.append(f"{source}: 缺少历史材料标识")
        for number, line in prose(path):
            for link in re.findall(r"\]\(([^ )]+)\)", re.sub(r"`[^`]*`", "", line)):
                url = urlsplit(link)
                if url.scheme or url.netloc:
                    continue
                count += 1
                target = (path.parent / unquote(url.path)).resolve() if url.path else path
                if path in indexes:
                    indexes[path].add(target)
                if (
                    not target.is_relative_to(ROOT)
                    or not target.exists()
                    or (target.suffix == ".md" and target not in paths)
                ):
                    errors.append(f"{source}:{number}: 路径不存在 {link}")
                elif url.fragment and target.suffix == ".md" and unquote(url.fragment) not in headings(target):
                    errors.append(f"{source}:{number}: 标题不存在 {link}")
    for path in sorted(paths):
        if not path.is_relative_to(docs) or path == docs / "README.md":
            continue
        past = path.is_relative_to(archive) and path != archive / "README.md"
        index = (archive if past else docs) / "README.md"
        if path not in indexes[index]:
            kind = "历史索引" if past else "文档导航"
            errors.append(f"{path.relative_to(ROOT)}: 请在{kind} {index.relative_to(ROOT)} 添加入口")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"通过 {len(paths)} 份文档，{count} 处仓库内链接")


if __name__ == "__main__":
    check()
