"""
Business logic, kept out of the route handlers.

Layers, from the camera inwards::

    face_service      decode a frame, detect a face, produce an embedding
    face_index        search enrolled embeddings (swappable for pgvector)
    liveness          challenge-response state machine
    identity_service  enrol / identify / delete -- owns the face_data writes
    auth_service      account creation and password verification
    login_service     the audit trail

Routes are allowed to import services; services never import routes.
"""

__all__ = [
    "auth_service",
    "face_index",
    "face_service",
    "health_service",
    "identity_service",
    "liveness",
    "login_service",
    "passkey_service",
    "session_service",
]
