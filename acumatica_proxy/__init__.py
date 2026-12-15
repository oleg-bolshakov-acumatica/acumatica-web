"""Standalone backend for Acumatica Site MCP."""

from contextvars import ContextVar


request_deadline = ContextVar("request_deadline", default=None)
