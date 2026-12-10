import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

from .models import Contract, Dependency, Operation, Parameter

METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
MAX_BYTES = 2_000_000


def load_spec(path: Path) -> dict[str, Any]:
    with path.open("rb") as stream:
        blob = stream.read(MAX_BYTES + 1)
    if len(blob) > MAX_BYTES:
        raise ValueError("OpenAPI file exceeds 2 MB")
    spec = yaml.safe_load(blob)
    if not isinstance(spec, dict):
        raise ValueError("Expected an OpenAPI object")
    return spec


def analyze(spec: dict[str, Any]) -> Contract:
    if not str(spec.get("openapi", "")).startswith("3."):
        raise ValueError("Expected OpenAPI 3.x")
    diagnostics: set[str] = set()
    remaining = 100_000

    def dereference(value, refs=(), depth=0):
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 80:
            raise ValueError("OpenAPI document exceeds reference expansion limits")
        if isinstance(value, list):
            return [dereference(item, refs, depth + 1) for item in value]
        if not isinstance(value, dict):
            return value
        if "$ref" in value:
            name = value["$ref"]
            if not isinstance(name, str) or not name.startswith("#/"):
                raise ValueError("Only local OpenAPI JSON pointers are supported")
            if name in refs:
                diagnostics.add(f"Recursive schema reference {name}")
                return value
            target = spec
            try:
                for segment in name[2:].split("/"):
                    key = segment.replace("~1", "/").replace("~0", "~")
                    target = target[int(key) if isinstance(target, list) else key]
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise ValueError(f"Unresolved reference {name}") from exc
            return dereference(target, (*refs, name), depth + 1)
        return {key: dereference(item, refs, depth + 1) for key, item in value.items()}

    operations = {}
    links = []
    for path, raw_item in spec.get("paths", {}).items():
        item = dereference(raw_item)
        for method in METHODS.intersection(item):
            data = item[method]
            name = data.get("operationId", f"{method.upper()} {path}")
            if name in operations:
                raise ValueError(f"Duplicate operation ID {name}")
            params = {
                (parameter["in"], parameter["name"]): parameter
                for parameter in item.get("parameters", []) + data.get("parameters", [])
            }
            body = data.get("requestBody", {})
            responses = data.get("responses", {})
            operations[name] = Operation(
                id=name,
                method=method.upper(),
                path=path,
                parameters=[
                    Parameter(
                        name=p["name"],
                        location=p["in"],
                        required=p.get("required", False),
                        schema=p.get("schema", {}),
                    )
                    for p in params.values()
                ],
                body=json_schema(body),
                body_required=body.get("required", False),
                responses={
                    str(code): json_schema(resp) for code, resp in responses.items()
                },
                security=data.get("security", spec.get("security", [])),
            )
            for status, resp in responses.items():
                for link in resp.get("links", {}).values():
                    links.append((name, str(status), link))
    if not operations:
        raise ValueError("OpenAPI contains no supported operations")
    mappings = defaultdict(list)
    for producer, status, link in links:
        consumer = operations.get(link.get("operationId"))
        if consumer is None:
            diagnostics.add(f"Unresolved link from {producer}")
            continue
        for raw_name, expression in link.get("parameters", {}).items():
            if not isinstance(expression, str) or not expression.startswith(
                "$response.body#/"
            ):
                continue
            location, sep, key = raw_name.partition(".")
            for param in consumer.parameters:
                if param.name == (key if sep else location) and (
                    not sep or param.location == location
                ):
                    mappings[consumer.id, param.location, param.name].append(
                        (producer, expression.removeprefix("$response.body#/"), status)
                    )

    dependencies = []
    for op in sorted(operations.values(), key=lambda op: op.id):
        for param in op.parameters:
            key = op.id, param.location, param.name
            matches = mappings[key]
            if not matches:
                matches = [
                    (other.id, field, status)
                    for other in operations.values()
                    if other.id != op.id and other.method == "POST"
                    for status, schema in other.responses.items()
                    if status.startswith("2") and schema
                    for field, shape in schema.get("properties", {}).items()
                    if normalize(field) == normalize(param.name)
                    and shape.get("type") == param.schema_.get("type")
                ]
            matches = sorted(set(matches))
            if len(matches) > 1:
                diagnostics.add(f"Ambiguous dependency {op.id}.{param.name}")
            elif not matches and param.required and param.location == "path":
                diagnostics.add(f"Missing producer {op.id}.{param.name}")
            dependencies.extend(
                Dependency(
                    producer=producer,
                    field=field,
                    consumer=op.id,
                    parameter=param.name,
                    location=param.location,
                    status=status,
                )
                for producer, field, status in matches
            )

    graph = defaultdict(set)
    for dep in dependencies:
        graph[dep.producer].add(dep.consumer)
    visited, active = set(), set()

    def visit(node):
        if node in active:
            diagnostics.add(f"Possible dependency cycle through {node}")
        elif node not in visited:
            visited.add(node)
            active.add(node)
            for child in sorted(graph[node]):
                visit(child)
            active.remove(node)

    for node in sorted(operations):
        visit(node)
    return Contract(
        operations=dict(sorted(operations.items())),
        dependencies=dependencies,
        diagnostics=sorted(diagnostics),
    )


def json_schema(component):
    contents = component.get("content", {})
    return contents.get("application/json", {}).get("schema")


def normalize(value):
    return re.sub("[^a-z0-9]", "", value.lower())


def field_value(data, pointer):
    for token in pointer.split("/"):
        key = token.replace("~1", "/").replace("~0", "~")
        data = data[int(key) if isinstance(data, list) else key]
    return data
