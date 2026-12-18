"""Spec-driven development for Python."""

from .loader import SpecError, discover, load_spec
from .model import Spec
from .render import render_markdown

__all__ = ["Spec", "SpecError", "discover", "load_spec", "render_markdown"]
__version__ = "0.2.2"
