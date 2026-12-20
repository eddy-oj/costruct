"""Keep edited AI participation as a proposal until its source is verified."""
from pydantic import TypeAdapter, ValidationError
from .schemas import BpmnAgentActivityBinding

_ADAPTER = TypeAdapter(BpmnAgentActivityBinding)


def draft_agent_binding(binding, previous=None):
    if binding is None or binding.schema_version == 3:
        return binding
    if binding.mapping_state != "verified":
        return binding
    if previous is not None:
        try:
            if binding == _ADAPTER.validate_python(previous):
                return binding
        except ValidationError:
            # Legacy native metadata cannot verify a newly supplied value.
            pass
    value = binding.model_dump(mode="json")
    value["mapping_state"] = "needs_review"
    value["unresolved_reasons"] = ["Changed participation requires source verification."]
    return _ADAPTER.validate_python(value)
