from __future__ import annotations

from .normative_codec import translate_bpmn_normative_di
from .schemas import BpmnProcessDocument


def translate_bpmn_document_geometry(
    document: BpmnProcessDocument,
    *,
    dx: float,
    dy: float,
) -> BpmnProcessDocument:
    """Rigidly translate native, DI, and normative geometry together."""

    if dx == 0.0 and dy == 0.0:
        return document
    diagram = document.diagram
    if diagram is not None:
        diagram = diagram.model_copy(update={
            "shapes": [
                item.model_copy(update={"x": item.x + dx, "y": item.y + dy})
                for item in diagram.shapes
            ],
            "edges": [
                item.model_copy(update={
                    "source_point": (
                        item.source_point.model_copy(update={
                            "x": item.source_point.x + dx,
                            "y": item.source_point.y + dy,
                        })
                        if item.source_point is not None else None
                    ),
                    "target_point": (
                        item.target_point.model_copy(update={
                            "x": item.target_point.x + dx,
                            "y": item.target_point.y + dy,
                        })
                        if item.target_point is not None else None
                    ),
                    "waypoints": [
                        point.model_copy(update={"x": point.x + dx, "y": point.y + dy})
                        for point in item.waypoints
                    ],
                })
                for item in diagram.edges
            ],
        }, deep=True)
    normative = document.normative_document
    if normative is not None and document.diagram is not None:
        normative = translate_bpmn_normative_di(
            normative,
            dx=dx,
            dy=dy,
            diagram_occurrence_key=(
                document.normative_projection_selection.diagram_occurrence_key
                if document.normative_projection_selection is not None else None
            ),
        )
    return document.model_copy(update={
        "process": document.process.model_copy(update={
            "x": document.process.x + dx,
            "y": document.process.y + dy,
        }),
        "diagram": diagram,
        "normative_document": normative,
    }, deep=True)
