import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEXT_PATTERNS = ("*.py", "*.json", "*.yaml", "*.yml", "*.toml", "*.md")


def test_repository_has_portable_skill_shape():
    assert (ROOT / "SKILL.md").is_file()
    assert (ROOT / "agents/openai.yaml").is_file()
    assert (ROOT / "scripts").is_dir()
    assert (ROOT / "references").is_dir()
    assert (ROOT / "assets").is_dir()
    ignored = set((ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())
    assert {
        "docs",
        ".xiaok/",
        ".worktrees/",
        ".governance-log/",
        ".governance-claims/",
    }.issubset(ignored)


def test_optional_local_docs_link_never_enters_repository_contract():
    docs = ROOT / "docs"
    if docs.is_symlink():
        assert docs.resolve().is_dir()

    committed_text = "\n".join(
        path.read_text(encoding="utf-8")
        for suffix in TEXT_PATTERNS
        for path in ROOT.rglob(suffix)
        if ".git" not in path.parts
        and ".worktrees" not in path.parts
        and ".governance-claims" not in path.parts
        and ".governance-log" not in path.parts
        and "evals/work" not in path.as_posix()
    )
    assert not re.search(r"/Users/[^/]+/projects/mydocs", committed_text)
