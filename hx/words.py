"""What the models are told: one text for every part, in the folder texts."""
from importlib.resources import files


def text(name: str) -> str:
    return (files(__package__) / "texts" / f"{name}.md").read_text(encoding="utf-8").strip()
