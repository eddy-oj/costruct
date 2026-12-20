"""BPMN Group stage names stored as categoryValue entries.

A BPMN Group has no ``name`` attribute. Its visible label is the ``value`` of
the ``categoryValue`` named by ``categoryValueRef``. Groups made in Costruct
share one definitions-level ``category`` (``Category_Steps``) with one value
per group. Imported categories are never rewritten unless the user edits or
removes the group that uses them.
"""
from __future__ import annotations

from lxml import etree

from .schemas import BpmnDomainError

MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
DI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
SHARED_CATEGORY_ID = "Category_Steps"
SHARED_CATEGORY_NAME = "Steps"


def _model(local: str) -> str:
    return f"{{{MODEL_NS}}}{local}"


def _definitions(element: etree._Element) -> etree._Element:
    root = element.getroottree().getroot()
    if root.tag != _model("definitions"):
        raise BpmnDomainError("bpmn_group_category_invalid", "This group is not inside BPMN definitions")
    return root


def _used_ids(root: etree._Element) -> set[str]:
    return {item.get("id") for item in root.iter() if isinstance(item.tag, str) and item.get("id")}


def _unique_id(root: etree._Element, preferred: str) -> str:
    used = _used_ids(root)
    candidate, suffix = preferred, 2
    while candidate in used:
        candidate = f"{preferred}_{suffix}"
        suffix += 1
    return candidate


def local_reference(element: etree._Element, value: str | None) -> str | None:
    """Return the same-document ID named by a QName reference, if any."""
    value = (value or "").strip()
    if not value:
        return None
    if ":" not in value:
        return value
    prefix, local = value.split(":", 1)
    namespace = element.nsmap.get(prefix)
    if namespace in {"", _definitions(element).get("targetNamespace")}:
        return local
    return None


def shared_stage_category(root: etree._Element) -> etree._Element:
    """Return the shared stage category, creating it once when absent."""
    root = _definitions(root)
    for child in root:
        if child.tag == _model("category") and child.get("id") == SHARED_CATEGORY_ID:
            return child
    category = etree.Element(_model("category"), id=_unique_id(root, SHARED_CATEGORY_ID), name=SHARED_CATEGORY_NAME)
    # Category is a root element: it must precede diagrams and relationships.
    at = next(
        (
            index for index, child in enumerate(root)
            if isinstance(child.tag, str) and (
                etree.QName(child).namespace == DI_NS or child.tag == _model("relationship")
            )
        ),
        len(root),
    )
    root.insert(at, category)
    return category


def add_stage_value(root: etree._Element, value: str, *, preferred_id: str) -> etree._Element:
    category = shared_stage_category(root)
    return etree.SubElement(category, _model("categoryValue"), id=_unique_id(_definitions(root), preferred_id), value=value)


def category_value_users(root: etree._Element, value_id: str) -> list[etree._Element]:
    """Elements that reference one categoryValue: groups and flow elements."""
    users = []
    for item in _definitions(root).iter():
        if not isinstance(item.tag, str):
            continue
        if item.tag == _model("group") and local_reference(item, item.get("categoryValueRef")) == value_id:
            users.append(item)
        elif item.tag == _model("categoryValueRef") and local_reference(item, item.text) == value_id:
            users.append(item)
    return users


def group_category_value(group: etree._Element) -> etree._Element | None:
    value_id = local_reference(group, group.get("categoryValueRef"))
    if value_id is None:
        return None
    matches = [
        item for item in _definitions(group).iter(_model("categoryValue"))
        if item.get("id") == value_id
    ]
    return matches[0] if len(matches) == 1 else None


def set_group_stage_name(group: etree._Element, name: str) -> etree._Element:
    """Rename a group's stage without renaming any other user of its value."""
    if group.tag != _model("group"):
        raise BpmnDomainError("bpmn_group_category_invalid", "Only a BPMN group has a stage name")
    group.attrib.pop("name", None)
    current = group_category_value(group)
    if current is not None and category_value_users(group, current.get("id")) == [group]:
        current.set("value", name)
        return current
    created = add_stage_value(group, name, preferred_id=f"{group.get('id')}_stage")
    group.set("categoryValueRef", created.get("id"))
    return created


def create_group_stage(group: etree._Element, name: str) -> etree._Element:
    """Attach a newly created group to a new value in the shared category."""
    created = add_stage_value(group, name, preferred_id=f"{group.get('id')}_stage")
    group.set("categoryValueRef", created.get("id"))
    return created


def orphaned_category_elements(groups: list[etree._Element], deleted: set[int]) -> list[etree._Element]:
    """Category values (and emptied categories) used only by removed groups.

    ``deleted`` holds ``id()`` of every element being removed, so a value
    still referenced by a surviving group or flow element is kept.
    """
    result: list[etree._Element] = []
    seen: set[int] = set()
    emptied: dict[int, etree._Element] = {}
    for group in groups:
        value = group_category_value(group)
        if value is None or id(value) in seen:
            continue
        users = category_value_users(group, value.get("id"))
        if any(id(user) not in deleted for user in users):
            continue
        seen.add(id(value))
        result.append(value)
        category = value.getparent()
        if category is not None and category.tag == _model("category"):
            emptied[id(category)] = category
    for category in emptied.values():
        values = [child for child in category if child.tag == _model("categoryValue")]
        if all(id(child) in seen for child in values):
            result.append(category)
    return result
