from dataclasses import dataclass
from pathlib import Path

import yaml

from .models import GenreConfig
from .store import digest


@dataclass(frozen=True)
class Genre:
    config: GenreConfig
    grammar: str
    fingerprint: str

    @classmethod
    def parse(cls, source: str, expected_id: str):
        opening, separator, rest = source.partition("\n")
        if opening.strip() != "---" or not separator:
            raise ValueError(f"{expected_id} requires YAML frontmatter.")
        lines = rest.splitlines()
        closing = next((i for i, line in enumerate(lines) if line.strip() == "---"), -1)
        if closing < 0:
            raise ValueError(f"{expected_id} requires closing YAML frontmatter.")
        config = GenreConfig.model_validate(yaml.safe_load("\n".join(lines[:closing])))
        grammar = "\n".join(lines[closing + 1:]).strip()
        if config.id != expected_id or not grammar or len(grammar) > 8000:
            raise ValueError(f"{expected_id} needs a matching id and a visual grammar of 1–8,000 characters.")
        return cls(config, grammar, digest(source))

    def snapshot(self):
        return {"config": self.config.model_dump(), "grammar": self.grammar, "fingerprint": self.fingerprint}


def discover(folder: Path):
    genres, errors = {}, {}
    for path in sorted(folder.glob("*.md")):
        try:
            genres[path.stem] = Genre.parse(path.read_text(encoding="utf-8-sig"), path.stem)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            errors[path.name] = str(exc)
    return genres, errors
