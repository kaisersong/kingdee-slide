class KingdeeSlideError(Exception):
    """Base error for deterministic Kingdee slide generation."""


class ContractError(KingdeeSlideError, ValueError):
    """Raised when structured data violates the shared contract."""


class StaleDocumentError(ContractError):
    """Raised when an Agent patch's expected_document_hash no longer
    matches the current document -- a concurrent edit landed first.
    Callers should treat this as `stale_document` and must not produce
    any partial/half-applied result."""


class InputSchemaError(ContractError):
    """Raised when raw scenario input violates its declared JSON schema."""


class ScenarioNotFoundError(KingdeeSlideError, LookupError):
    """Raised when a requested scenario is not registered."""


class RenderError(KingdeeSlideError):
    """Raised when validated data cannot be rendered."""
