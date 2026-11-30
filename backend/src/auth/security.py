# backend/src/auth/security.py
import os
from datetime import datetime, timedelta
from typing import Optional
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from src.auth.permissions import ROLE_DEFINITIONS
from src.config import CFG

# Secrets (Should be Env Vars in prod)
SECRET_KEY = CFG.JWT_SECRET
ALGORITHM = CFG.ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES = CFG.ACCESS_TOKEN_EXPIRE_MINUTES

# pwd_context = CryptContext(schemes=["plaintext"], deprecated="auto")
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")

def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def hash_password(password):
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=15)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt

async def get_current_user(token: str = Depends(oauth2_scheme)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        role: str = payload.get("role")
        if username is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    # FIRST-LOGIN PASSWORD CHANGE: a Super Admin whose initial (default) password has
    # not been changed yet cannot use the system — not even with a token issued before
    # this rule applied (e.g. a session still open from before an update).
    if role == "FASA SUPER ADMIN":
        try:
            from src.auth.database import get_user  # local import: database imports this module
            record = get_user(username)
        except Exception:
            record = None
        if record and len(record) > 8 and record[8] == 1:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="The initial Super Admin password must be changed before the system can be used. Please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    # Calculate permissions based on role
    grants = ROLE_DEFINITIONS.get(role, [])
    
    return {"username": username, "role": role, "grants": grants}

# Helper class for response model
from pydantic import BaseModel
class Token(BaseModel):
    access_token: str
    token_type: str
    role: str
    username: str


# Add this to backend/src/auth/security.py

def verify_token_manually(token: str):
    """
    Decodes a JWT token string directly (for SSE/WebSockets where headers aren't available).
    Returns True if valid, False if invalid/expired.
    """
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            return False
        return True
    except JWTError:
        return False





# # src/auth/security.py
# # File: src/auth/security.py Handles password hashing.

# import bcrypt

# def hash_password(password: str) -> str:
#     """Hash a password for storing."""
#     salt = bcrypt.gensalt()
#     return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')

# def verify_password(stored_hash: str, provided_password: str) -> bool:
#     """Verify a stored password against one provided by user."""
#     return bcrypt.checkpw(provided_password.encode('utf-8'), stored_hash.encode('utf-8'))