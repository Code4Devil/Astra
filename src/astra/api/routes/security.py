"""
Security, Human Approvals & Emergency Stop REST Endpoints for Astra 2.0.
"""

from typing import Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from astra.api.security import SessionTokenAuth

router = APIRouter(prefix="/api/v2/security", tags=["security"])


class ChallengeResolveRequest(BaseModel):
    approved: bool = Field(description="Whether the user grants or denies authorization")
    nonce: str = Field(description="Single-use cryptographic nonce associated with the challenge")


@router.get("/challenges")
async def list_challenges(
    request: Request,
    _auth: str = Depends(SessionTokenAuth()),
) -> List[Dict[str, Any]]:
    """Returns all active, unexpired Tier 2 challenges requiring human approval."""
    gateway = getattr(request.app.state, "security_gateway", None)
    if not gateway:
        return []
    return gateway.list_pending_challenges()


@router.post("/challenges/{challenge_id}/resolve")
async def resolve_challenge(
    request: Request,
    challenge_id: str,
    payload: ChallengeResolveRequest,
    _auth: str = Depends(SessionTokenAuth()),
) -> Dict[str, Any]:
    """
    Submits user approval or rejection for a pending Tier 2 security challenge.
    Enforces nonce validation and single-use replay protection.
    """
    gateway = getattr(request.app.state, "security_gateway", None)
    if not gateway:
        raise HTTPException(status_code=503, detail="SecurityGateway not initialized.")

    success, msg = gateway.resolve_challenge(
        challenge_id=challenge_id,
        approved=payload.approved,
        nonce=payload.nonce,
    )
    if not success:
        raise HTTPException(status_code=400, detail=msg)

    return {"status": "resolved", "approved": payload.approved, "message": msg}


@router.post("/emergency_stop")
async def emergency_stop(
    request: Request,
    _auth: str = Depends(SessionTokenAuth()),
) -> Dict[str, Any]:
    """
    Global Emergency Kill Switch:
    Immediately halts all tool executions, aborts child processes, and revokes pending challenges.
    """
    stop_manager = getattr(request.app.state, "emergency_stop", None)
    if not stop_manager:
        raise HTTPException(status_code=503, detail="EmergencyStopManager not initialized.")

    result = await stop_manager.trigger(trigger_source="api_request")
    return result
