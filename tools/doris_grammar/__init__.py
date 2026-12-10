"""Doris Parser Toolkit: compile the Apache Doris ANTLR grammar into parsers.

The toolkit is the single source of truth for the Python, Go and Rust
libraries in this repository.  It reads the vendored ``grammar/*.g4`` files
and emits parse tables plus a language neutral IR::

    python -m doris_grammar build

Nothing here is needed at runtime by the generated libraries.
"""

__all__ = ["__version__"]
__version__ = "0.1.0"
