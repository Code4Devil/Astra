"""
Astra 2.0 FastAPI Service Boundary Package.
"""

from astra.api.app import create_app
from astra.api.security import SessionTokenAuth

__all__ = ["create_app", "SessionTokenAuth"]
