"""Lossless transport aliases for source identifiers, never for verbatim text."""

import re
from . import core

IDENTIFIER = re.compile(
    r"(?:D[0-9a-f]{24}(?:N\d+)?|K[0-9a-f]{24}|(?:WEB:)?W[0-9a-f]{20}|CAT:[A-Za-z0-9._:-]+)\Z"
)
ALIAS = re.compile(r"(?<![A-Za-z0-9_])REF[PE]\d+(?![A-Za-z0-9_])")
LITERAL = {"quote", "text", "original_text", "source_text"}


class ReferenceCodec:
    def __init__(self, data):
        self.forward = {}
        self.reverse = {}
        counts = {"P": 0, "E": 0}

        def collect(value, key=None):
            if key in LITERAL:
                return
            if isinstance(value, dict):
                for k, v in value.items():
                    collect(k)
                    collect(v, k)
            elif isinstance(value, list):
                for v in value:
                    collect(v, key)
            elif (
                isinstance(value, str)
                and IDENTIFIER.fullmatch(value)
                and value not in self.forward
            ):
                kind = (
                    "P"
                    if value.startswith(("CAT:", "WEB:"))
                    or (value.startswith("D") and "N" not in value)
                    else "E"
                )
                counts[kind] += 1
                alias = f"REF{kind}{counts[kind]}"
                self.forward[value] = alias
                self.reverse[alias] = value

        collect(data)

    @property
    def binding(self):
        return core.digest(self.forward)

    def encode(self, value, key=None):
        if key in LITERAL:
            return value
        if isinstance(value, dict):
            return {self.forward.get(k, k): self.encode(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.encode(v, key) for v in value]
        if isinstance(value, str):
            return self.forward.get(value, value)
        return value

    def decode(self, value, key=None):
        if key in {"quote", "original_text", "source_text"}:
            return value
        if isinstance(value, dict):
            return {self.reverse.get(k, k): self.decode(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.decode(v, key) for v in value]
        if isinstance(value, str):

            def restore(match):
                if match[0] not in self.reverse:
                    raise ValueError("Unknown source transport reference: " + match[0])
                return self.reverse[match[0]]

            return ALIAS.sub(restore, value)
        return value
