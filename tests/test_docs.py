"""Navigation must survive both a working copy and a source archive."""

import subprocess

import pytest

from scripts import check_docs


def test_worktree_covers_module_docs_and_skips_generated_files(tmp_path, monkeypatch):
    monkeypatch.setattr(check_docs, "ROOT", tmp_path)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("generated/\n")
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated/output.md").write_text("[old](missing.md)")
    module = tmp_path / "frontend"
    module.mkdir()
    guide = module / "README.md"
    guide.write_text("[入口](../README.md#旧章节)")
    (tmp_path / "README.md").write_text("# 新章节")
    with pytest.raises(SystemExit, match="旧章节"):
        check_docs.check()
    guide.write_text("[入口](../README.md#新章节)")
    check_docs.check()


def test_archive_needs_notice_and_index(tmp_path, monkeypatch):
    monkeypatch.setattr(check_docs, "ROOT", tmp_path)
    archive = tmp_path / "docs/archive"
    archive.mkdir(parents=True)
    (tmp_path / "docs/README.md").write_text("[历史说明](archive/README.md)")
    index = archive / "README.md"
    index.write_text("# 旧设计")
    old = archive / "old.md"
    old.write_text("# 初稿")
    with pytest.raises(SystemExit, match="历史材料标识"):
        check_docs.check()
    old.write_text("> 历史材料")
    with pytest.raises(SystemExit, match="历史索引"):
        check_docs.check()
    index.write_text("[初稿](old.md)")
    check_docs.check()
    guide = tmp_path / "docs/new.md"
    guide.write_text("# 当前方案")
    with pytest.raises(SystemExit, match="文档导航"):
        check_docs.check()
