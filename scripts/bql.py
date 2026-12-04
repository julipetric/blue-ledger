"""beanquery for the engine: queries that leave the process's standard streams alone.

tatsu, which parses BQL, initializes colorama on every parse, and each initialization wraps
sys.stdout and sys.stderr once more. A process that runs many queries, such as the API
server or the demo generator, ends up with streams nested deeper than the recursion limit
and can no longer write. Colour serves only the parser's tracing, so its initialization is
disabled.
"""

from __future__ import annotations

from beanquery import query
from tatsu import color

color.init = lambda: None

run_query = query.run_query
