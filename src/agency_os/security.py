from __future__ import annotations

import os
import jwt
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any
from fastapi import HTTPException, Request, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from passlib.context import CryptContext
from cryptography.fernet import Fernet
from .config import MASTER_KEY

# Password hashing context
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer()

# Secret for JWT signing
JWT_SECRET = os.getenv("AGENCY_JWT_SECRET", MASTER_KEY or "fallback-secret-for-dev-only")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 # 24 hours for dev

class SecretVault:
    """
    Handles encryption and decryption of API keys using the system MASTER_KEY.
    """
    def __init__(self):
        # Ensure the key is 32 bytes and base64 encoded for Fernet
        # We use a deterministic approach to derive the Fernet key from MASTER_KEY
        import hashlib
        import base64

        raw_key = (MASTER_KEY or "fallback-master-key-for-dev").encode()
        hashed_key = hashlib.sha256(raw_key).digest()
        self.fernet = Fernet(base64.urlsafe_b64encode(hashed_key))

    def encrypt(self, text: str) -> str:
        return self.fernet.encrypt(text.encode()).decode()

    def decrypt(self, token: str) -> str:
        return self.fernet.decrypt(token.encode()).decode()

class AuthManager:
    @staticmethod
    def hash_password(password: str) -> str:
        return pwd_context.hash(password)

    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        return pwd_context.verify(plain_password, hashed_password)

    @staticmethod
    def create_access_token(data: Dict[str, Any]) -> str:
        to_encode = data.copy()
        expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
        to_encode.update({"exp": expire})
        return jwt.encode(to_encode, JWT_SECRET, algorithm=ALGORITHM)

    @staticmethod
    def decode_access_token(token: str) -> Optional[Dict[str, Any]]:
        try:
            return jwt.decode(token, JWT_SECRET, algorithms=[ALGORITHM])
        except (jwt.PyJWTError, Exception):
            return None

async def get_current_user(request: Request, creds: HTTPAuthorizationCredentials = Depends(security)) -> Dict[str, Any]:
    token = creds.credentials

    # DEV BYPASS: Allow 'dev-token' for local testing to avoid 401 errors
    if token == "dev-token":
        return {"sub": "dev-user", "workspace_id": "default", "role": "admin"}

    payload = AuthManager.decode_access_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    return payload

def workspace_isolation(user: Dict[str, Any], required_workspace: Optional[str] = None):
    """
    Ensures the user has access to the requested workspace.
    """
    user_workspace = user.get("workspace_id", "default")
    if required_workspace and user_workspace != required_workspace:
        raise HTTPException(status_code=403, detail="Access denied to this workspace")
    return user_workspace
