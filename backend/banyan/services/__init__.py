"""Synchronous business logic shared by REST, MCP and the worker (docs/02 §3).

Services never import ``channels/`` and never wait on the network; permission rules are decided
here on an ``Actor``.
"""
