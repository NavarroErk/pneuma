from fastapi import Header, Depends, HTTPException
import secrets
import hashlib
import sqlite3
from datetime import datetime
from db import get_db, insert_session_to_db, select_session_by_token_hash, select_user_by_id

SESSION_DAYS = 7

def hash_token(token: str) -> str:
    """Hash a session token for storing in the database"""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    return token_hash

def get_current_user(
    authorization: str | None = Header(None),
    conn: sqlite3.Connection = Depends(get_db)
) -> str:
    """Get the logged-in user from the Authorization header.

    Args:
        authorization (str | None): the "Bearer <token>" header
        conn (sqlite3.Connection): database connection

    Returns:
        str: the user's id

    Raises:
        HTTPException: 401 if the token is missing, invalid or expired
    """
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Not logged in")
    
    raw_token = authorization[7:]
    # hash the token with SHA-256
    token_hash = hash_token(raw_token)
    # find session with the hash and expires_at > now 
    now = int(datetime.now().timestamp())
    session_row = select_session_by_token_hash(token_hash, now, conn)
    # if none raise 401, else return user_id
    if session_row is None:
        raise HTTPException(status_code=401, detail="Session expired")

    return session_row["user_id"]

def require_admin(
    user_id: str = Depends(get_current_user),
    conn: sqlite3.Connection = Depends(get_db)
) -> str:
    """Allow only admins. Returns the user's id, or raises 403 if they're not an admin."""
    if get_user_role(user_id, conn) != "admin":
        raise HTTPException(403, "Admin only")
    return user_id

def create_session(
    user_id: str, 
    conn: sqlite3.Connection
) -> str:
    """Create a 7-day session for the user and return the raw token to send to the client."""

    rand_token = secrets.token_urlsafe(32)
    # turn text to bytes, hash it (sha256), return 64char str
    token_hash = hash_token(rand_token)
    now = int(datetime.now().timestamp())
    expires_at = now + (SESSION_DAYS * 86400)
    
    insert_session_to_db(user_id, token_hash, expires_at, conn)
    # return raw token
    return rand_token

def get_username(
    user_id: str,
    conn: sqlite3.Connection
) -> str:
    """Get a user's username ("JohnDoe123"), or raise 404 if the user doesn't exist."""
    user_row = select_user_by_id(user_id, conn)
    if user_row is None:
        raise HTTPException(status_code=404, detail="User not found")
    username = user_row["username"]
    return username

def get_user_role(
    user_id: str,
    conn: sqlite3.Connection
) -> str:
    """Get a user's role ("admin" or "user"), or raise 404 if the user doesn't exist."""
    user_row = select_user_by_id(user_id, conn)
    if user_row is None:
        raise HTTPException(status_code=404, detail="User not found")
    role = user_row["role"]
    return role