"""
Helper to convert Pydantic models into Anthropic-compatible JSON schemas
for use with output_config.format (structured outputs).

Anthropic's structured outputs require:
  - additionalProperties: false on all objects
  - All properties marked as required
  - No unsupported constraints (minimum, maximum, minLength, maxLength)
  - Constraints moved to descriptions instead
"""

import copy
import logging
from typing import Any

from pydantic import BaseModel

logger = logging.getLogger(__name__)


def _enforce_strict_objects(schema: dict[str, Any]) -> dict[str, Any]:
    """
    Recursively walk a JSON schema and:
      1. Add additionalProperties: false to all object types
      2. Make all properties required
      3. Move unsupported numeric constraints to descriptions
      4. Resolve $defs / definitions references inline
    """
    schema = copy.deepcopy(schema)

    # Resolve top-level $defs if present
    defs = schema.pop("$defs", schema.pop("definitions", {}))
    if defs:
        schema = _resolve_refs(schema, defs)

    return _process_node(schema)


def _resolve_refs(node: Any, defs: dict[str, Any]) -> Any:
    """Recursively resolve $ref pointers."""
    if isinstance(node, dict):
        if "$ref" in node:
            ref_path = node["$ref"]  # e.g. "#/$defs/ScoreBreakdown"
            ref_name = ref_path.split("/")[-1]
            if ref_name in defs:
                resolved = copy.deepcopy(defs[ref_name])
                # Merge any sibling keys (like description) with the resolved ref
                for k, v in node.items():
                    if k != "$ref":
                        resolved.setdefault(k, v)
                return _resolve_refs(resolved, defs)
            return node  # unresolved ref, leave as-is
        return {k: _resolve_refs(v, defs) for k, v in node.items()}
    elif isinstance(node, list):
        return [_resolve_refs(item, defs) for item in node]
    return node


def _process_node(node: Any) -> Any:
    """Recursively process a schema node to make it Anthropic-compatible."""
    if not isinstance(node, dict):
        return node

    schema_type = node.get("type")

    # Handle object types
    if schema_type == "object" and "properties" in node:
        node["additionalProperties"] = False
        # Make all properties required
        node["required"] = list(node["properties"].keys())
        # Recurse into properties
        for prop_name, prop_schema in node["properties"].items():
            node["properties"][prop_name] = _process_node(prop_schema)

    # Handle array types
    if schema_type == "array" and "items" in node:
        node["items"] = _process_node(node["items"])

    # Handle anyOf / allOf
    for combiner in ("anyOf", "allOf", "oneOf"):
        if combiner in node:
            node[combiner] = [_process_node(sub) for sub in node[combiner]]

    # Move unsupported numeric constraints to description
    unsupported_constraints = {}
    for constraint in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
                       "multipleOf", "minLength", "maxLength", "minItems", "maxItems"):
        if constraint in node:
            unsupported_constraints[constraint] = node.pop(constraint)

    if unsupported_constraints:
        desc_parts = []
        if "description" in node:
            desc_parts.append(node["description"])
        for k, v in unsupported_constraints.items():
            desc_parts.append(f"{k}: {v}")
        node["description"] = ". ".join(desc_parts)

    # Remove title (not needed, can bloat schema)
    node.pop("title", None)

    return node


def pydantic_to_anthropic_schema(
    model_class: type[BaseModel],
    *,
    use_aliases: bool = True,
) -> dict[str, Any]:
    """
    Convert a Pydantic model class to an Anthropic-compatible JSON schema dict.

    Args:
        model_class: The Pydantic model class to convert.
        use_aliases: If True, use field aliases in the schema (e.g., "from" instead of "from_agent").

    Returns:
        A dict suitable for output_config.format.schema
    """
    mode = "serialization" if use_aliases else "validation"
    raw_schema = model_class.model_json_schema(mode=mode)
    return _enforce_strict_objects(raw_schema)


def make_output_config(
    model_class: type[BaseModel],
    *,
    use_aliases: bool = True,
) -> dict[str, Any]:
    """
    Build the full output_config dict for an Anthropic API call.

    Usage:
        response = client.messages.create(
            ...,
            output_config=make_output_config(FeatureManifest),
        )

    Returns:
        {"format": {"type": "json_schema", "schema": {...}}}
    """
    schema = pydantic_to_anthropic_schema(model_class, use_aliases=use_aliases)
    return {
        "format": {
            "type": "json_schema",
            "schema": schema,
        }
    }


def make_array_output_config(
    item_model_class: type[BaseModel],
    *,
    use_aliases: bool = True,
) -> dict[str, Any]:
    """
    Build output_config for a JSON array of Pydantic model instances.

    Since Anthropic requires the top-level schema to be an object,
    we wrap the array in {"items": [...]}.

    Usage:
        response = client.messages.create(
            ...,
            output_config=make_array_output_config(RankedFeature),
        )

    The LLM output will be: {"items": [...]}
    """
    item_schema = pydantic_to_anthropic_schema(item_model_class, use_aliases=use_aliases)
    wrapper_schema = {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": item_schema,
            }
        },
        "required": ["items"],
        "additionalProperties": False,
    }
    return {
        "format": {
            "type": "json_schema",
            "schema": wrapper_schema,
        }
    }
