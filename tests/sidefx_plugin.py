"""A beancount plugin module whose import is observable: `IMPORTS` grows each time it runs.

The engine's tests point `plugin` directives at this module to prove the loader never
imports it.
"""

IMPORTS: list[str] = []
IMPORTS.append(__name__)

__plugins__ = ()
