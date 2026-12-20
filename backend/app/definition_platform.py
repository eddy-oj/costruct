"""Values shared with the platform whose definition library a project connects to.

Every value is derived from one configured key (``DEFINITION_PLATFORM_KEY``),
so a deployment can match the vocabulary its connected platform already uses
without changing code. The default key is ``platform``.
"""

from .config import settings

PLATFORM_KEY = settings.definition_platform_key
PLATFORM_ROLE_KIND = PLATFORM_KEY
PLATFORM_AGENT_ROLE_KIND = f"{PLATFORM_KEY}_agent"
PLATFORM_OPERATIONS_FAMILY = f"{PLATFORM_KEY}_operations"
PLATFORM_BOUNDARY = f"{PLATFORM_KEY}_boundary"
PLATFORM_DEFINITION_KIND = f"{PLATFORM_KEY}_definition"
PLATFORM_SOURCE_SYSTEM = PLATFORM_KEY
