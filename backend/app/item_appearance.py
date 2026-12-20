"""Field-level reusable-item defaults and propagation to canvas placements."""

# API field -> (node section, node key, metadata key, legacy default)
ITEM_APPEARANCE = {
    "icon": ("payload", "icon", "glyph", "◆"),
    "node_shape": ("payload", "nodeShape", "node_shape", "rounded_rectangle"),
    "fill_color": ("style", "fill", "node_fill_color", "#101c2d"),
    "border_color": ("style", "stroke", "node_border_color", "#67e8f9"),
    "text_color": ("style", "textColor", "node_text_color", "#e2e8f0"),
    "font_family": ("label", "fontFamily", "node_font_family", "Archivo"),
    "font_size": ("label", "fontSize", "node_font_size", 14),
    "fill_opacity": ("style", "fillOpacity", "node_fill_opacity", 1),
    "border_opacity": ("style", "strokeOpacity", "node_border_opacity", .9),
    "text_opacity": ("style", "textOpacity", "node_text_opacity", 1),
    "text_align": ("label", "textAlign", "node_text_align", "center"),
    "vertical_align": ("label", "verticalAlign", "node_vertical_align", "middle"),
    "corner_radius": ("style", "cornerRadius", "node_corner_radius", 9),
}


def radius_default(shape):
    return 0 if shape == "rectangle" else "pill" if shape == "pill" else 9


def apply_item_appearance(node, old_metadata, changes, preserve_custom):
    """Return whether this placement changed, retaining unrelated nested fields."""
    sections = {key: dict(getattr(node, key) or {}) for key in ("payload", "style", "label")}
    old_shape = sections["payload"].get("nodeShape", "rounded_rectangle")
    for field, value in changes.items():
        section, key, metadata_key, default = ITEM_APPEARANCE[field]
        prior_default = old_metadata.get(metadata_key, radius_default(old_metadata.get("node_shape")) if field == "corner_radius" else default)
        node_default = radius_default(old_shape) if field == "corner_radius" else default
        current = sections[section].get(key, node_default)
        if field.endswith("_color"):
            current = current.lower() if isinstance(current, str) else current
            prior_default = prior_default.lower() if isinstance(prior_default, str) else prior_default
        if preserve_custom and current != prior_default:
            continue
        sections[section][key] = value
        if field == "text_color":
            sections["style"]["textColorExplicit"] = True
    changed = False
    for section, values in sections.items():
        if values != (getattr(node, section) or {}):
            setattr(node, section, values)
            changed = True
    return changed
