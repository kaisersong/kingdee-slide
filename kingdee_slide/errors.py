class KingdeeSlideError(Exception):
    """Base error for deterministic Kingdee slide generation."""


class ContractError(KingdeeSlideError, ValueError):
    """Raised when structured data violates the shared contract."""


class ScenarioNotFoundError(KingdeeSlideError, LookupError):
    """Raised when a requested scenario is not registered."""


class RenderError(KingdeeSlideError):
    """Raised when validated data cannot be rendered."""
