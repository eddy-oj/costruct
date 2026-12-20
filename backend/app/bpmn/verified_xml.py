"""An exact parse result for reuse within one canonical write.

Only the strict XML parser creates this proof. Both the input bytes and every
field of the parsed graph are stamped, so mutation invalidates the proof.
This does not replace schema/reference checks or native projection parity.
"""
from dataclasses import dataclass
import hashlib
from .normative_document import BpmnNormativeDocumentV1


@dataclass(frozen=True, slots=True, init=False)
class VerifiedNormativeXml:
    document: BpmnNormativeDocumentV1
    xml_sha256: str
    byte_count: int
    graph_sha256: str

    @classmethod
    def parse(cls, xml, *, import_catalog=None):
        from .normative_codec import parse_bpmn_normative_document
        from .normative_operations import normative_authoring_graph_sha256
        raw = xml.encode('utf-8') if isinstance(xml,str) else bytes(xml)
        document = parse_bpmn_normative_document(raw,import_catalog=import_catalog)
        proof = object.__new__(cls)
        object.__setattr__(proof,'document',document)
        object.__setattr__(proof,'xml_sha256',hashlib.sha256(raw).hexdigest())
        object.__setattr__(proof,'byte_count',len(raw))
        object.__setattr__(proof,'graph_sha256',normative_authoring_graph_sha256(document))
        return proof

    def matches(self, xml):
        from .normative_operations import normative_authoring_graph_sha256
        try:
            raw = xml.encode('utf-8') if isinstance(xml,str) else bytes(xml)
            return (len(raw)==self.byte_count and hashlib.sha256(raw).hexdigest()==self.xml_sha256
                and self.document.source_sha256==self.xml_sha256 and self.document.source_bytes==self.byte_count
                and normative_authoring_graph_sha256(self.document)==self.graph_sha256)
        except (AttributeError,TypeError,ValueError):
            return False


def matches_legacy_declarationless_xml(document, serialized, stored):
    """Accept only old, source-stamped XML missing the canonical declaration.

    The remaining bytes must match exactly; changing any content, source hash
    or byte count still fails the ordinary authority/version checks.
    """
    if not isinstance(stored,str) or not isinstance(serialized,str):return False
    raw=stored.encode('utf-8')
    return (serialized=="<?xml version='1.0' encoding='UTF-8'?>\n"+stored
        and stored.startswith('<') and not stored.startswith('<?xml')
        and document.source_sha256==hashlib.sha256(raw).hexdigest()
        and document.source_bytes==len(raw))
