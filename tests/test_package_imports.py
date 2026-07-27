from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
import zipfile


ROOT = Path(__file__).resolve().parents[1]
POLICY_MEMBER = "kingdee_slide/fragmentation-policy-v1.json"
POLICY_SHA256 = "013f38bd9467d7bdd6c51fe4a0e29aebb69bc2705a3f43cb8b5cf11a411650f1"
FORBIDDEN_PREFIXES = (
    "kingdee_slide.ir",
    "kingdee_slide.editor",
    "kingdee_slide.scenarios",
    "kingdee_slide.pipeline",
    "kingdee_slide.renderer",
    "bs4",
    "playwright",
)


def _run_isolated(script: str, *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=cwd or ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )


def _assert_subprocess_ok(result: subprocess.CompletedProcess[str], issue: str) -> None:
    assert result.returncode == 0, (
        f"{issue}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _poison_import_script(target: str, missing_issue: str) -> str:
    return textwrap.dedent(
        f"""
        import importlib
        import importlib.abc
        import sys

        forbidden = {FORBIDDEN_PREFIXES!r}

        class Poison(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if any(fullname == item or fullname.startswith(item + ".") for item in forbidden):
                    raise AssertionError("TASK_1B0_FORBIDDEN_IMPORT:" + fullname)
                return None

        sys.meta_path.insert(0, Poison())
        try:
            importlib.import_module({target!r})
        except ModuleNotFoundError as exc:
            if exc.name == {target!r}:
                raise AssertionError({missing_issue!r}) from None
            raise
        leaked = sorted(
            name
            for name in sys.modules
            if any(name == item or name.startswith(item + ".") for item in forbidden)
        )
        assert not leaked, "TASK_1B0_FORBIDDEN_MODULE_LEAK:" + repr(leaked)
        """
    )


def test_fragmentation_public_cold_import_does_not_load_forbidden_modules():
    result = _run_isolated(
        _poison_import_script(
            "kingdee_slide.fragmentation",
            "TASK_1B0_FRAGMENTATION_INTERFACE_MISSING",
        )
    )
    _assert_subprocess_ok(result, "TASK_1B0_FRAGMENTATION_COLD_IMPORT_FAILED")


def test_canonical_json_public_cold_import_does_not_load_forbidden_modules():
    result = _run_isolated(
        _poison_import_script(
            "kingdee_slide.canonical_json",
            "TASK_1B0_CANONICAL_JSON_INTERFACE_MISSING",
        )
    )
    _assert_subprocess_ok(result, "TASK_1B0_CANONICAL_JSON_COLD_IMPORT_FAILED")


def test_root_ir_exports_are_lazy_and_identity_preserving():
    script = """
import importlib
import sys

import kingdee_slide
assert "kingdee_slide.ir" not in sys.modules, "TASK_1B0_ROOT_EAGERLY_LOADED_IR"
assert not {name for name in vars(kingdee_slide) if not name.startswith("_")}

from kingdee_slide import Component, KingdeeDeck, Slide, SourceTrace
ir = importlib.import_module("kingdee_slide.ir")
assert Component is ir.Component is kingdee_slide.Component
assert KingdeeDeck is ir.KingdeeDeck is kingdee_slide.KingdeeDeck
assert Slide is ir.Slide is kingdee_slide.Slide
assert SourceTrace is ir.SourceTrace is kingdee_slide.SourceTrace
assert kingdee_slide.ir is ir
assert {name for name in vars(kingdee_slide) if not name.startswith("_")} == {
    "Component", "KingdeeDeck", "Slide", "SourceTrace", "errors", "ir"
}
namespace = {}
exec("from kingdee_slide import *", namespace)
assert {name for name in namespace if not name.startswith("_")} == set(kingdee_slide.__all__)
"""
    _assert_subprocess_ok(
        _run_isolated(script), "TASK_1B0_ROOT_LAZY_IDENTITY_CONTRACT_FAILED"
    )


def test_root_ir_submodule_from_import_remains_compatible():
    from_first = """
import importlib
import sys
import kingdee_slide
assert "kingdee_slide.ir" not in sys.modules
from kingdee_slide import ir as from_ir
import kingdee_slide.ir
direct_ir = kingdee_slide.ir
dynamic_ir = importlib.import_module("kingdee_slide.ir")
assert from_ir is direct_ir is dynamic_ir
assert kingdee_slide.errors is sys.modules["kingdee_slide.errors"]
from kingdee_slide import Component, KingdeeDeck, Slide, SourceTrace
assert (Component, KingdeeDeck, Slide, SourceTrace) == (
    from_ir.Component, from_ir.KingdeeDeck, from_ir.Slide, from_ir.SourceTrace
)
assert "ir" not in kingdee_slide.__all__ and "errors" not in kingdee_slide.__all__
assert "ir" not in kingdee_slide._LAZY_IR_EXPORTS
"""
    direct_first = """
import importlib
import sys
import kingdee_slide
assert "kingdee_slide.ir" not in sys.modules
import kingdee_slide.ir
direct_ir = kingdee_slide.ir
from kingdee_slide import ir as from_ir
dynamic_ir = importlib.import_module("kingdee_slide.ir")
assert from_ir is direct_ir is dynamic_ir
assert kingdee_slide.errors is sys.modules["kingdee_slide.errors"]
from kingdee_slide import Component, KingdeeDeck, Slide, SourceTrace
assert (Component, KingdeeDeck, Slide, SourceTrace) == (
    direct_ir.Component, direct_ir.KingdeeDeck, direct_ir.Slide, direct_ir.SourceTrace
)
"""
    _assert_subprocess_ok(
        _run_isolated(from_first), "TASK_1B0_ROOT_FROM_IMPORT_FIRST_FAILED"
    )
    _assert_subprocess_ok(
        _run_isolated(direct_first), "TASK_1B0_ROOT_DIRECT_IMPORT_FIRST_FAILED"
    )


def test_root_dir_and_unknown_attribute_contract_are_preserved():
    script = """
import importlib
import kingdee_slide

exports = {"Component", "KingdeeDeck", "Slide", "SourceTrace"}
assert exports <= set(dir(kingdee_slide))
assert not {name for name in vars(kingdee_slide) if not name.startswith("_")}
for name in ("TYPE_CHECKING", "Any", "import_module", "unknown_name"):
    try:
        getattr(kingdee_slide, name)
    except AttributeError as exc:
        message = str(exc)
        assert "kingdee_slide" in message and name in message
    else:
        raise AssertionError("TASK_1B0_ROOT_UNKNOWN_ATTRIBUTE_ACCEPTED:" + name)
assert not ({"TYPE_CHECKING", "Any", "import_module"} & set(vars(kingdee_slide)))

for name in kingdee_slide.__all__:
    getattr(kingdee_slide, name)
assert {name for name in dir(kingdee_slide) if not name.startswith("_")} == {
    "Component", "KingdeeDeck", "Slide", "SourceTrace", "errors", "ir"
}
assert not any(
    name.startswith("_") and not name.startswith("__")
    for name in dir(kingdee_slide)
)
"""
    _assert_subprocess_ok(
        _run_isolated(script), "TASK_1B0_ROOT_DIR_ATTRIBUTE_CONTRACT_FAILED"
    )


def test_fragmentation_policy_is_present_in_built_wheel_and_loads_without_source_tree(
    tmp_path: Path,
):
    source = tmp_path / "clean-source"
    source.mkdir()
    shutil.copy2(ROOT / "pyproject.toml", source / "pyproject.toml")
    shutil.copytree(
        ROOT / "kingdee_slide",
        source / "kingdee_slide",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    wheel_dir = tmp_path / "wheel"
    wheel_dir.mkdir()
    build = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            str(wheel_dir),
            str(source),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    _assert_subprocess_ok(build, "TASK_1B0_WHEEL_BUILD_FAILED")
    wheels = tuple(wheel_dir.glob("*.whl"))
    assert len(wheels) == 1
    expected_bytes = (ROOT / POLICY_MEMBER).read_bytes()
    assert hashlib.sha256(expected_bytes).hexdigest() == POLICY_SHA256
    with zipfile.ZipFile(wheels[0]) as archive:
        json_members = sorted(
            name
            for name in archive.namelist()
            if name.startswith("kingdee_slide/") and name.endswith(".json")
        )
        assert json_members == [POLICY_MEMBER]
        assert archive.read(POLICY_MEMBER) == expected_bytes

    target = tmp_path / "installed"
    install = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--target",
            str(target),
            str(wheels[0]),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    _assert_subprocess_ok(install, "TASK_1B0_WHEEL_INSTALL_FAILED")

    cwd = tmp_path / "sentinel-cwd"
    cwd.mkdir()
    (cwd / "fragmentation-policy-v1.json").write_text(
        '{"id":"cwd-sentinel"}\n', encoding="utf-8"
    )
    sibling = tmp_path / "source-sibling" / "kingdee_slide"
    sibling.mkdir(parents=True)
    (sibling / "fragmentation-policy-v1.json").write_text(
        '{"id":"source-sentinel"}\n', encoding="utf-8"
    )
    script = textwrap.dedent(
        f"""
        import hashlib
        import importlib.resources
        import pathlib
        import sys
        sys.path.insert(0, {str(target)!r})
        import kingdee_slide
        from kingdee_slide.fragmentation import load_fragmentation_policy
        package_file = pathlib.Path(kingdee_slide.__file__).resolve()
        assert package_file.is_relative_to(pathlib.Path({str(target)!r}).resolve())
        raw = importlib.resources.files("kingdee_slide").joinpath(
            "fragmentation-policy-v1.json"
        ).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == {POLICY_SHA256!r}
        policy = load_fragmentation_policy()
        assert policy.raw_sha256 == {POLICY_SHA256!r}
        """
    )
    isolated = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )
    _assert_subprocess_ok(
        isolated, "TASK_1B0_INSTALLED_POLICY_AUTHORITY_FAILED"
    )
