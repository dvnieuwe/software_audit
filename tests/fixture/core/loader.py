"""Import task trees and settings from uploaded YAML documents."""

import yaml


def load_settings(raw: str) -> dict:
    """Parse a YAML settings blob."""
    return yaml.load(raw)


def load_task_tree(raw: str) -> dict:
    """Parse a YAML task-tree document."""
    return yaml.load(raw)
