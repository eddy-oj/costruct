from app.routers import boards as boards_router


def test_paint_snapshot_keeps_card_title_weight_and_subtitle():
    node = {
        "id": "n1", "model_object_id": None, "node_type": "rect", "x": 0, "y": 0, "width": 300, "height": 200,
        "style": {"borderStyle": "dashed"}, "lift": 0, "parent_node_id": None, "sort_order": 0, "revision": 1,
        "label": {"text": "Technical design", "fontWeight": "bold", "subtitle": "Runtime components", "subtitleFontSize": 13},
        "payload": {"linkDisplay": "list"},
    }
    packed = boards_router.pack_paint_snapshot({"nodes": [node], "edges": []})
    row = packed["nodes"][0]
    label = dict(zip(boards_router.PAINT_LABEL_FIELD_ORDER, row[8]))
    assert label["fontWeight"] == "bold"
    assert label["subtitle"] == "Runtime components"
    assert label["subtitleFontSize"] == 13
    assert packed["nodeStyles"][row[7]]["borderStyle"] == "dashed"
    assert row[11]["linkDisplay"] == "list"


def test_paint_label_fields_only_grow_at_the_end():
    assert boards_router.PAINT_LABEL_FIELD_ORDER[:10] == (
        "text", "anchor", "offsetX", "offsetY", "rotation", "fontSize", "fontFamily",
        "wrapText", "textAlign", "verticalAlign",
    )


def test_paint_snapshot_keeps_tree_branch_connectors_and_card_tree_settings():
    node = {
        "id": "n1", "model_object_id": None, "node_type": "rect", "x": 0, "y": 0, "width": 300, "height": 80,
        "style": {}, "lift": 0, "parent_node_id": None, "sort_order": 0, "revision": 1,
        "label": {"text": "Accounts payable"},
        "payload": {"treeStartsFolded": True, "linkedItemId": "item-1", "linkedItemName": "Accounts payable"},
    }
    edge = {
        "id": "e1", "source_node_id": "n1", "target_node_id": "n1", "source": {"port": "left"}, "target": {"port": "left"},
        "waypoints": [], "routing": "smoothstep", "label": "", "directed": False, "rewirable": True,
        "sort_order": 0, "revision": 1, "style": {"stroke": "#333", "strokeWidth": 2, "treeBranch": True},
    }
    packed = boards_router.pack_paint_snapshot({"nodes": [node], "edges": [edge]})
    assert packed["nodes"][0][11]["treeStartsFolded"] is True
    assert packed["nodes"][0][11]["linkedItemId"] == "item-1"
    assert any(style.get("treeBranch") is True for style in packed["edgeStyles"])


def test_paint_snapshot_keeps_card_title_badge():
    badge = {"text": "7", "shape": "square", "fill": "#1b2f52", "textColor": "#92afff"}
    node = {
        "id": "n1", "model_object_id": None, "node_type": "rect", "x": 0, "y": 0, "width": 300, "height": 200,
        "style": {}, "lift": 0, "parent_node_id": None, "sort_order": 0, "revision": 1,
        "label": {"text": "Design first", "titleBadge": badge},
        "payload": {},
    }
    packed = boards_router.pack_paint_snapshot({"nodes": [node], "edges": []})
    label = dict(zip(boards_router.PAINT_LABEL_FIELD_ORDER, packed["nodes"][0][8]))
    assert label["titleBadge"] == badge
