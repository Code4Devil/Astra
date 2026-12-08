"""
Authentication and Authorization Security Dependencies for Astra 2.0 FastAPI Boundary.
"""

from pathlib import Path
from typing import Optional

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from astra.core.security_token import verify_session_token

bearer_scheme = HTTPBearer(auto_error=False)


class SessionTokenAuth:
    """Dependency that verifies incoming HTTP requests possess the valid runtime session token."""

    def __init__(self, token_path: Optional[Path] = None):
        self.token_path = token_path

    async def __call__(
        self,
        request: Request,
        credentials: Optional[HTTPAuthorizationCredentials] = Security(bearer_scheme),
    ) -> str:
        if not credentials or not credentials.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing Bearer authorization token.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        token = credentials.credentials

        # Resolve token path: explicit -> app.state.lifecycle.token_path -> settings -> default
        path = self.token_path
        if path is None and hasattr(request.app, "state"):
            lifecycle = getattr(request.app.state, "lifecycle", None)
            if lifecycle and hasattr(lifecycle, "token_path"):
                path = lifecycle.token_path
            elif getattr(request.app.state, "settings", None):
                path = request.app.state.settings.get_session_token_path()

        if not verify_session_token(token, path):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session authorization token.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        return token
