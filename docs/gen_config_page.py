import html
import json
import re
from collections.abc import Iterator
from typing import Final, TypeAliasType

import mkdocs_gen_files
from pydantic import SecretStr
from pydantic.fields import FieldInfo

from app.config.settings import env_fields

DOCKER_VARIABLES: Final[tuple[tuple[str, str, str], ...]] = (
    ("IMAGE_REF", "tg-alerter:dev", "Image that `compose.yaml` runs"),
    ("HOST_PORT", "8026", "Host port bound on 127.0.0.1"),
)


def type_name(field: FieldInfo) -> str:
    """Format a field type for a Markdown table cell."""
    annotation = field.annotation
    if isinstance(annotation, TypeAliasType):
        annotation = annotation.__value__

    name = str(annotation).replace("<class '", "").replace("'>", "")
    name = re.sub(r"\b(?:[a-z_]+\.)+([A-Za-z_]\w*)", r"\1", name)

    # A backslash-escaped pipe stays visible inside a code span, so use an HTML entity.
    return f"<code>{html.escape(name).replace('|', '&#124;')}</code>"


def default_value(field: FieldInfo) -> str:
    """Format a field default for a Markdown table cell; secret defaults are never shown."""
    if field.is_required():
        return "required"
    value = field.get_default(call_default_factory=True)
    if value is None or isinstance(value, SecretStr):
        return "—"
    return f"`{json.dumps(value, default=str)}`"


def table(rows: Iterator[tuple[str, FieldInfo]]) -> list[str]:
    """Build a configuration table from setting fields."""
    lines = ["| Variable | Type | Default | Description |", "| --- | --- | --- | --- |"]
    for variable, field in rows:
        description = field.description or ""
        lines.append(
            f"| `{variable}` | {type_name(field)} | {default_value(field)} | {description} |"
        )
    return lines


lines = [
    "# Configuration",
    "",
    "This page is generated from `app.config.Settings`. Values are read from `TG_ALERTER_*` "
    "environment variables and `.env`; the process environment wins.",
    "",
    "## Application",
    "",
]
lines += table(env_fields())

lines += [
    "",
    "## Docker Compose",
    "",
    "Read by Compose, not by `Settings`.",
    "",
    "| Variable | Default | Description |",
    "| --- | --- | --- |",
]
lines += [f"| `{name}` | `{default}` | {text} |" for name, default, text in DOCKER_VARIABLES]

with mkdocs_gen_files.open("configuration.md", "w") as fd:
    fd.write("\n".join(lines) + "\n")

mkdocs_gen_files.set_edit_path("configuration.md", "../src/app/config/settings.py")
