"""openfantasy — vendor-neutral fantasy sports data platform.

Reads leagues, rosters and matchups from vendor providers (Yahoo, ESPN, Sleeper),
normalises them into the OpenBook Fantasy profile, stores them in a local SQLite
database, and exposes that database over an HTTP API and an MCP server.

Design rule: the core has no third-party runtime dependencies. HTTP is stdlib
``urllib``; the API and MCP servers are optional extras.
"""

__version__ = "0.1.0"
