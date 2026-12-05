"""Check a module's written contract against upstream's source.

usage: schema_check.py <interfaces/*.json> <askcos2_core> <upstream module dir>
                       [candidate lib.rs]

Reads upstream with `ast`, never by importing it: the gateway's wrappers pull
in pydantic, pymongo and a module config at import time, and the serving
handler pulls in torch. A parse needs none of that, and it keeps the check
pure enough to run in a build sandbox.

What it compares, for the fields the contract names:

- the gateway's request model: field names, declared types and defaults
- the serving handler's own defaults, which it reads with `.get(name, default)`
- the gateway's response model

It reports drift in both directions: a contract field upstream no longer has,
and an upstream field the contract does not mention. The second is the one
that matters on a flake bump, because a new field silently takes its default
on the candidate side.

Exit status is the number of discrepancies.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

interface_path, core_path, module_path = (Path(p) for p in sys.argv[1:4])
contract = json.loads(interface_path.read_text())

problems: list[str] = []
notes: list[str] = []


def fail(message: str) -> None:
    problems.append(message)


def parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(), filename=str(path))


def classes(tree: ast.Module) -> dict[str, ast.ClassDef]:
    return {n.name: n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}


def literal(node: ast.expr | None):
    """The value of a literal expression, or the sentinel below."""
    if node is None:
        return MISSING
    try:
        return ast.literal_eval(node)
    except ValueError:
        return UNKNOWN


class Sentinel:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


MISSING = Sentinel("<missing>")
UNKNOWN = Sentinel("<not a literal>")


def pydantic_fields(cls: ast.ClassDef) -> dict[str, dict]:
    """Field name -> {type, default} for an annotated pydantic model."""
    fields = {}
    for statement in cls.body:
        if not isinstance(statement, ast.AnnAssign) or not isinstance(
            statement.target, ast.Name
        ):
            continue
        name = statement.target.id
        declared = ast.unparse(statement.annotation)
        default = MISSING
        value = statement.value
        # Field(default=..., ...) / Field(default_factory=...) / a bare default.
        if isinstance(value, ast.Call) and getattr(value.func, "id", "") == "Field":
            for keyword in value.keywords:
                if keyword.arg == "default":
                    default = literal(keyword.value)
                elif keyword.arg == "default_factory":
                    factory = ast.unparse(keyword.value)
                    default = {"list": [], "dict": {}}.get(factory, UNKNOWN)
        elif value is not None:
            default = literal(value)
        fields[name] = {"type": declared, "default": default}
    return fields


# ---------------------------------------------------------------- the gateway

gateway_file = core_path / "wrappers" / "retro" / "template_relevance.py"
if not gateway_file.is_file():
    fail(f"gateway wrapper not found at {gateway_file}")
    print("\n".join(problems))
    sys.exit(len(problems))

gateway = classes(parse(gateway_file))

request_model = "RetroTemplRelInput"
if request_model not in gateway:
    fail(f"{gateway_file.name}: no class {request_model}; the wrapper was renamed")
else:
    fields = pydantic_fields(gateway[request_model])
    wanted = contract["request"]
    for name, spec in wanted.items():
        if name not in fields:
            fail(f"request field {name!r} is in the contract but not in {request_model}")
            continue
        declared, default = fields[name]["type"], fields[name]["default"]
        if declared != spec["type"]:
            fail(
                f"request field {name!r}: contract says {spec['type']}, "
                f"{request_model} says {declared}"
            )
        expected = spec["gateway_default"]
        if expected is None:
            if default is not MISSING:
                fail(
                    f"request field {name!r}: contract says it has no gateway "
                    f"default, {request_model} defaults to {default!r}"
                )
        elif default != expected:
            fail(
                f"request field {name!r}: contract says gateway default "
                f"{expected!r}, {request_model} says {default!r}"
            )
    for name in fields:
        if name not in wanted:
            fail(
                f"{request_model} has field {name!r}, which the contract does not "
                f"mention; the candidate would ignore it"
            )

# The filter's allowed operators.
if "AttributeFilter" in gateway:
    filter_fields = pydantic_fields(gateway["AttributeFilter"])
    declared = filter_fields.get("logic", {}).get("type", "")
    gateway_values = contract["attribute_filter"]["logic"]["gateway_values"]
    expected = "Literal[" + ", ".join(repr(v) for v in gateway_values) + "]"
    if declared.replace('"', "'") != expected.replace('"', "'"):
        fail(f"AttributeFilter.logic: contract says {expected}, upstream says {declared}")
else:
    fail("gateway wrapper has no AttributeFilter class")

# The response.
result_model = "RetroTemplRelResult"
if result_model not in gateway:
    fail(f"no class {result_model} in {gateway_file.name}")
else:
    fields = pydantic_fields(gateway[result_model])
    wanted = contract["response"]["per_smiles"]
    for name, declared in wanted.items():
        if name not in fields:
            fail(f"response field {name!r} is in the contract but not in {result_model}")
        elif fields[name]["type"] != declared:
            fail(
                f"response field {name!r}: contract says {declared}, "
                f"{result_model} says {fields[name]['type']}"
            )
    for name in fields:
        if name not in wanted:
            fail(f"{result_model} has field {name!r}, which the contract does not mention")

# ---------------------------------------------------------------- the handler

handler_file = module_path / "templ_rel_handler.py"
if not handler_file.is_file():
    fail(f"serving handler not found at {handler_file}")
else:
    # The handler's defaults appear as data[0]["body"].get(name, default).
    handler_defaults: dict[str, object] = {}
    for node in ast.walk(parse(handler_file)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and len(node.args) == 2
            and isinstance(node.args[0], ast.Constant)
        ):
            handler_defaults[node.args[0].value] = literal(node.args[1])

    for name, spec in contract["request"].items():
        expected = spec["handler_default"]
        if expected is None:
            continue
        if name not in handler_defaults:
            fail(
                f"request field {name!r}: contract says the handler defaults it to "
                f"{expected!r}, but the handler does not read it with a default"
            )
        elif handler_defaults[name] != expected:
            fail(
                f"request field {name!r}: contract says handler default {expected!r}, "
                f"handler says {handler_defaults[name]!r}"
            )
    for name, value in handler_defaults.items():
        if name not in contract["request"]:
            fail(
                f"the handler reads request field {name!r} (default {value!r}), "
                f"which the contract does not mention"
            )

    # The "pseudo-molecule" rewrite the candidate has to reproduce.
    source = handler_file.read_text()
    magic = '"(" + reaction_smarts.replace(">>", ")>>(") + ")"'
    if magic not in source:
        fail(
            "the handler no longer builds the pseudo-molecule SMARTS as "
            f"{magic}; the candidate's reaction_smarts_one must follow it"
        )

    # Upstream's own warning that this part is not to be changed.
    if "DO NOT TOUCH" not in source:
        notes.append(
            "the handler's 'IMPORTANT MAGIC from v1. DO NOT TOUCH' comment is gone; "
            "that block may have been reworked"
        )

# -------------------------------------------------------------- the candidate

candidate_file = Path(sys.argv[4]) if len(sys.argv) > 4 else None
if candidate_file and candidate_file.is_file():
    source = candidate_file.read_text()
    # The candidate's Options::default must match the handler's defaults.
    for name, spec in contract["request"].items():
        expected = spec["handler_default"]
        if expected is None or name not in ("max_num_templates", "max_cum_prob"):
            continue
        if f"{name}: {expected}" not in source:
            fail(
                f"{candidate_file.name}: Options::default does not set "
                f"{name} to {expected} as the handler does"
            )

for note in notes:
    print(f"note {note}")
for problem in problems:
    print(f"FAIL {problem}")
if not problems:
    print(
        f"ok   {contract['module']}: contract agrees with the gateway, the handler"
        + (" and the candidate" if candidate_file else "")
    )
sys.exit(len(problems))
