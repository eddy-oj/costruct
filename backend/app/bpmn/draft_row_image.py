"""An owned before-image with exact reusable journal JSON bytes."""
from collections.abc import Mapping
import json

from ..immutable_json import _immutable, _readonly


class _DraftRowImage(Mapping):
    __slots__ = ("_encoded",)

    def __init__(self, value):
        from .draft_journal import canonical_draft_json
        encoded = canonical_draft_json(value)
        object.__setattr__(self, "_encoded", encoded)

    @property
    def _data(self):
        # A serializer receives an independent tree. Keep only immutable bytes
        # between uses instead of retaining a second full batch of live rows.
        return json.loads(self._encoded)

    def __getitem__(self, key):
        return _readonly(self._data[key])

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)

    def __deepcopy__(self, memo):
        return json.loads(self._encoded)

    __setattr__ = __delattr__ = _immutable
