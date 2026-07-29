from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from jsonschema import Draft202012Validator

from .errors import ContractError, InputSchemaError, ScenarioNotFoundError
from .ir import PAGE_ROLES, parse_identity_capability


REQUIRED_SCENARIO_MEMBERS = (
    "id",
    "policy_version",
    "supported_roles",
    "normalize",
    "plan",
    "validate",
)
MANIFEST_FIELDS = frozenset(
    {
        "id",
        "display_name",
        "version",
        "module",
        "input_schema",
        "policy_version",
        "supported_roles",
        "trigger_hints",
        "asset_packs",
    }
)


@dataclass(frozen=True)
class ScenarioManifest:
    id: str
    display_name: str
    version: str
    module: str
    input_schema: str
    policy_version: str
    supported_roles: frozenset[str]
    trigger_hints: tuple[str, ...]
    asset_packs: tuple[str, ...]
    path: Path

    @classmethod
    def load(cls, path: str | Path) -> "ScenarioManifest":
        manifest_path = Path(path).resolve()
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ContractError(f"cannot load scenario manifest: {manifest_path}") from exc
        if not isinstance(payload, Mapping) or set(payload) != MANIFEST_FIELDS:
            missing = MANIFEST_FIELDS - set(payload) if isinstance(payload, Mapping) else MANIFEST_FIELDS
            extra = set(payload) - MANIFEST_FIELDS if isinstance(payload, Mapping) else set()
            detail = f"missing={sorted(missing)}, extra={sorted(extra)}"
            raise ContractError(f"invalid scenario manifest fields: {detail}")
        schema_path = PurePosixPath(str(payload["input_schema"]))
        if schema_path.is_absolute() or ".." in schema_path.parts:
            raise ContractError(f"unsafe scenario schema path: {schema_path}")
        supported_roles = frozenset(str(role) for role in payload["supported_roles"])
        if not supported_roles or not supported_roles.issubset(PAGE_ROLES):
            raise ContractError("scenario manifest contains unsupported page roles")
        manifest = cls(
            id=str(payload["id"]),
            display_name=str(payload["display_name"]),
            version=str(payload["version"]),
            module=str(payload["module"]),
            input_schema=schema_path.as_posix(),
            policy_version=str(payload["policy_version"]),
            supported_roles=supported_roles,
            trigger_hints=tuple(str(value) for value in payload["trigger_hints"]),
            asset_packs=tuple(str(value) for value in payload["asset_packs"]),
            path=manifest_path,
        )
        if not all(
            (
                manifest.id.strip(),
                manifest.display_name.strip(),
                manifest.version.strip(),
                manifest.module.strip(),
                manifest.policy_version.strip(),
                manifest.trigger_hints,
                manifest.asset_packs,
            )
        ):
            raise ContractError("scenario manifest contains empty required values")
        return manifest

    @property
    def schema_path(self) -> Path:
        return self.path.parent / self.input_schema


@dataclass(frozen=True)
class RegisteredScenario:
    implementation: Any
    manifest: ScenarioManifest
    input_schema: Mapping[str, Any]

    @property
    def id(self) -> str:
        return self.manifest.id

    @property
    def policy_version(self) -> str:
        return self.manifest.policy_version

    @property
    def supported_roles(self) -> frozenset[str]:
        return self.manifest.supported_roles

    def validate_input(self, raw: Any) -> None:
        if isinstance(raw, Mapping) and "identity" in raw:
            parse_identity_capability(raw)
        errors = sorted(
            Draft202012Validator(self.input_schema).iter_errors(raw),
            key=lambda error: tuple(str(part) for part in error.absolute_path),
        )
        if errors:
            error = errors[0]
            location = ".".join(str(part) for part in error.absolute_path) or "<root>"
            raise InputSchemaError(f"input schema invalid at {location}: {error.message}")

    def normalize(self, *args: Any, **kwargs: Any) -> Any:
        return self.implementation.normalize(*args, **kwargs)

    def plan(self, *args: Any, **kwargs: Any) -> Any:
        return self.implementation.plan(*args, **kwargs)

    def validate(self, *args: Any, **kwargs: Any) -> Any:
        return self.implementation.validate(*args, **kwargs)


class ScenarioRegistry:
    def __init__(self) -> None:
        self._scenarios: dict[str, RegisteredScenario] = {}

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._scenarios))

    def register_from_manifest(
        self,
        scenario: Any,
        manifest_path: str | Path,
    ) -> RegisteredScenario:
        for member in REQUIRED_SCENARIO_MEMBERS:
            if not hasattr(scenario, member):
                raise TypeError(f"missing scenario member: {member}")
        manifest = ScenarioManifest.load(manifest_path)
        if manifest.id in self._scenarios:
            raise ValueError(f"scenario already registered: {manifest.id}")
        if scenario.id != manifest.id:
            raise ValueError(f"scenario id mismatch: {scenario.id} != {manifest.id}")
        if type(scenario).__module__ != manifest.module:
            raise ValueError(
                f"scenario module mismatch: {type(scenario).__module__} != {manifest.module}"
            )
        if str(scenario.policy_version) != manifest.policy_version:
            raise ValueError(
                f"scenario policy version mismatch: {scenario.policy_version} != {manifest.policy_version}"
            )
        if frozenset(scenario.supported_roles) != manifest.supported_roles:
            raise ValueError("scenario supported roles mismatch")
        try:
            input_schema = json.loads(manifest.schema_path.read_text(encoding="utf-8"))
            Draft202012Validator.check_schema(input_schema)
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise ContractError(f"invalid scenario input schema: {manifest.schema_path}") from exc
        registered = RegisteredScenario(scenario, manifest, input_schema)
        self._scenarios[manifest.id] = registered
        return registered

    def register(
        self,
        identifier: str,
        scenario: Any,
        manifest_path: str | Path | None = None,
    ) -> RegisteredScenario:
        if manifest_path is None:
            raise TypeError("scenario manifest is required")
        registered = self.register_from_manifest(scenario, manifest_path)
        if identifier != registered.id:
            del self._scenarios[registered.id]
            raise ValueError(f"scenario id mismatch: {registered.id} != {identifier}")
        return registered

    def get(self, identifier: str) -> RegisteredScenario:
        try:
            return self._scenarios[identifier]
        except KeyError as exc:
            raise ScenarioNotFoundError(f"unknown scenario: {identifier}") from exc
