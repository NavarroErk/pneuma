from fastapi import FastAPI, Depends, Header, HTTPException, Form, File, UploadFile, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from slowapi import Limiter
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from contextlib import asynccontextmanager
from typing import Literal
from datetime import datetime
from logging.handlers import RotatingFileHandler
import logging
import os
import time
import uuid
import mimetypes
import asyncio
import sqlite3
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from config import init_directories, APP_SETTINGS_LIMITS, UPLOADS_DIR, LOGS_DIR, FRONTEND_DIR
from db import setup_admin, update_password_hash, insert_user, db_has_users, init_db, get_db, cleanup_loop, select_app_settings, update_app_setting, select_user_by_id, select_user_by_username, delete_session_by_token_hash
from auth import get_current_user, require_admin, create_session, hash_token, get_username, get_user_role



@asynccontextmanager
async def lifespan(app:FastAPI):
    init_db()

    task = asyncio.create_task(cleanup_loop())
    
    yield
    # shutdown logic (as necessary)
    task.cancel()

app = FastAPI(lifespan=lifespan)
init_directories()

# implement uvicorn logger
logger = logging.getLogger("uvicorn")
handler = RotatingFileHandler(LOGS_DIR / "app.log", maxBytes=10_000_000, backupCount=3)

# filter out the successful GET /entries polling from the logs
class SkipPolling(logging.Filter):
  def filter(self, record):
    msg = record.getMessage()
    return not ('"GET /entries HTTP' in msg and msg.endswith(" 200"))

logging.getLogger("uvicorn.access").addFilter(SkipPolling())

formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
formatter.converter = time.localtime
handler.setFormatter(formatter)
for name in ["uvicorn", "uvicorn.access"]:
    logging.getLogger(name).addHandler(handler)
    
    
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
@app.exception_handler(RateLimitExceeded)
def rate_limited(
  request: Request, 
  exc: RateLimitExceeded
) -> JSONResponse:
  """Log the rate limit hit and return a 429 with a 'detail' message for the frontend."""
  logger.warning(f"Rate limit hit: {get_remote_address(request)} on {request.url.path}")
  return JSONResponse({"detail": "Too many attempts, try again later"}, status_code=429)

hasher = PasswordHasher()


@app.get("/health")
def get_health() -> dict[str, str]:
  return {"status": "ok"}

@app.get("/config")
def get_config(
  conn: sqlite3.Connection = Depends(get_db)
) -> dict[str, bool | int]:
  """Public config for the frontend: whether setup is needed, plus all app settings."""
  app_settings = {"needs_setup": not db_has_users(conn)}
  app_settings = app_settings | select_app_settings(conn)
  return app_settings

@app.get("/me")
def get_me(
  user_id: str = Depends(get_current_user),
  conn: sqlite3.Connection = Depends(get_db)
) -> dict[str, str]:
  """Return the logged-in user's username and role."""
  username = get_username(user_id, conn)
  role = get_user_role(user_id, conn)
  
  return {
    "username": username,
    "role": role
  }
  
@app.put("/me/password", status_code=204)
@limiter.limit("5/minute")
def put_me_password(
  request: Request,
  user_id: str = Depends(get_current_user),
  current_password: str = Form(..., max_length=128),
  new_password: str = Form(..., min_length=4, max_length=128),
  conn: sqlite3.Connection = Depends(get_db)
) -> None:
  """Change the logged-in user's password. Raises 403 if the current password is wrong."""
  user_row = select_user_by_id(user_id, conn)
  if user_row is None:
    raise HTTPException(status_code=404, detail="User not found")
  try:
    hasher.verify(user_row["password_hash"], current_password)
    
  except VerifyMismatchError:
    logger.warning(f"Password change failed, current password incorrect for {user_row['username']}")
    raise HTTPException(403, "Current password is incorrect")
  
  new_password_hash = hasher.hash(new_password)
  
  update_password_hash(user_id, new_password_hash, conn)
  logger.info(f"Password changed for {user_row['username']}")
  
  
@app.post("/setup")
@limiter.limit("5/minute")
def post_setup(
  request: Request,
  username: str = Form(..., min_length=1, max_length=16),
  password: str = Form(..., min_length=4, max_length=128),
  conn: sqlite3.Connection = Depends(get_db)
) -> dict[str, str]:
  """Create the first admin account and log them in. Raises 409 if setup is already done."""
  username = username.strip()
  if not username:
    raise HTTPException(422, "Username can't be blank")
  user_id = str(uuid.uuid4())
  password_hash = hasher.hash(password)
  role = "admin"

  # attempt to create admin user, else raise 409
  if not setup_admin(user_id, username, password_hash, role, conn):
    logger.warning(f"Setup attempted after setup was already completed: {get_remote_address(request)}")
    raise HTTPException(409, "Setup is already complete")
  
  logger.info(f"Admin user created: {username}")
  # return json for browser to read
  return {"token" : create_session(user_id, conn)}

@app.post("/register")
@limiter.limit("5/minute")
def post_register(
  request: Request,
  username: str = Form(..., min_length=1, max_length=16),
  password: str = Form(..., min_length=4, max_length=128),
  conn: sqlite3.Connection = Depends(get_db)
) -> dict[str, str]:
  """Create a regular user and log them in. Raises 403 if registration is disabled, 409 if the username is taken."""
  app_settings = select_app_settings(conn)
  if app_settings["signups_enabled"] == 0: # signups disabled
    logger.warning(f"Registration attempt while disabled: {get_remote_address(request)}")
    raise HTTPException(status_code=403, detail="Signups are disabled")
  username = username.strip()
  if not username:
    raise HTTPException(422, "Username can't be blank")
  user_id = str(uuid.uuid4())
  password_hash = hasher.hash(password)
  role = "user"

  try:
    insert_user(user_id, username, password_hash, role, conn)
  except sqlite3.IntegrityError:
    logger.warning(f"Registration failed, username taken: {username}")
    raise HTTPException(status_code=409, detail="Username is taken")
  # return json for browser to read
  logger.info(f"User registered: {username}")
  return {"token" : create_session(user_id, conn)}


@app.post("/login")
@limiter.limit("5/minute")
def post_login(
  request: Request,
  username: str = Form(..., max_length=16),
  password: str = Form(..., max_length=128),
  conn: sqlite3.Connection = Depends(get_db)
) -> dict[str, str]:
  """Log in with username and password and return a session token. Raises 401 if either is wrong."""
  username = username.strip()
  row = select_user_by_username(username, conn)
  if row is None:
    logger.warning(f"Login failed, unknown user {username}: {get_remote_address(request)}")
    raise HTTPException(401, "Invalid username or password")
  
  try:
    hasher.verify(row["password_hash"], password)
    
  except VerifyMismatchError:
    logger.warning(f"Login failed, wrong password for {username}: {get_remote_address(request)}")
    raise HTTPException(401, "Invalid username or password")
  
  logger.info(f"User logged in: {username}")
  return {"token": create_session(row["id"], conn)}


@app.post("/logout", status_code=204)
def post_logout(
  authorization: str | None = Header(None),
  user_id: str = Depends(get_current_user),
  conn: sqlite3.Connection = Depends(get_db)
) -> None:
  """Log out by deleting the current session."""
  # get_current_user already returns 401 if missing, authorization is confirmed to be not None
  assert authorization is not None 
  raw_token = authorization[7:]
  token_hash = hash_token(raw_token)
  
  username = get_username(user_id, conn)

  delete_session_by_token_hash(token_hash, conn)
  logger.info(f"User logged out: {username}")

@app.get("/entries", response_model=None)
def get_entries(
  user_id: str = Depends(get_current_user), 
  conn: sqlite3.Connection = Depends(get_db)
) -> list[sqlite3.Row]:
  """List the logged-in user's entries that haven't expired, newest first."""
  entry_rows = conn.execute("""
      SELECT id, type, name, mime_type, size, created_at, expires_at
      FROM entries WHERE user_id = ? AND expires_at > ? ORDER BY created_at DESC
    """, [user_id, int(datetime.now().timestamp())]).fetchall()
  return entry_rows
  
@app.get("/entries/{entry_id}", response_model=None)
def get_entry_by_id(
  entry_id: str, 
  user_id: str = Depends(get_current_user), 
  conn: sqlite3.Connection = Depends(get_db)
) -> FileResponse | str:
  """Get one of the logged-in user's entries.

  Args:
      entry_id (str): the entry to get
      user_id (str): the logged-in user
      conn (sqlite3.Connection): database connection

  Returns:
      FileResponse | str: the file download, or the text for text entries

  Raises:
      HTTPException: 404 if the entry is missing, expired, or its file is gone
      HTTPException: 500 if the entry type is invalid
  """
  entry_row = conn.execute("""
    SELECT *
    FROM entries WHERE id = ? AND user_id = ? AND expires_at > ?
  """, [entry_id, user_id, int(datetime.now().timestamp())]).fetchone()
  
  # No entry exists for this entry_id
  if not entry_row:
    raise HTTPException(status_code=404, detail="Entry not found")
  
  if entry_row["type"] == "file":
    file_path = UPLOADS_DIR / entry_row["id"]
    
    if file_path.exists():
      # nosniff tells browser to use the type as given
      return FileResponse(file_path, filename=entry_row["name"], media_type=entry_row["mime_type"],
                          headers={"X-Content-Type-Options": "nosniff"})
    else:
      logger.warning(f"File missing on disk for entry {entry_id}")
      raise HTTPException(status_code=404, detail="Entry not found. Was it removed?")
  elif entry_row["type"] == "text":
    return entry_row["text_content"]
  
  logger.error(f"Invalid entry type for entry {entry_id}: {entry_row['type']}")
  raise HTTPException(status_code=500, detail="Invalid entry type")
    

@app.post("/entries")
async def post_entries(
  type: Literal["text", "file"] = Form(...),
  file: UploadFile | None = File(None),
  text: str | None = Form(None),
  ttl_minutes: int = Form(None, ge=1),
  user_id: str = Depends(get_current_user),
  conn: sqlite3.Connection = Depends(get_db)
) -> dict[str, str]:
  """Upload a text or file entry for the logged-in user.

  Args:
      type (str): "text" or "file"
      file (UploadFile | None): the file, for file entries
      text (str | None): the text, for text entries
      ttl_minutes (int | None): minutes until it expires; uses the default if not given
      user_id (str): the logged-in user
      conn (sqlite3.Connection): database connection

  Returns:
      dict[str, str]: the new entry's id

  Raises:
      HTTPException: 400 if the file or text is missing
      HTTPException: 413 if the file or text is over the limit
      HTTPException: 422 if the TTL is above the max
  """
  app_settings = select_app_settings(conn)
  if ttl_minutes is None:
    ttl_minutes = app_settings["default_ttl_minutes"]
  if ttl_minutes > app_settings["max_ttl_minutes"]:
    raise HTTPException(422, f"TTL can't exceed {app_settings["max_ttl_minutes"]} minutes")
  
  entry_id = str(uuid.uuid4())
  mime_type = None
  stored_path = None
  size = None
  text_content = None
  name = None
  
  if type == "file":
    if file is None:
      raise HTTPException(400, "No file provided")
    
    stored_path = str(UPLOADS_DIR / entry_id)
    size = 0
    name = file.filename or "untitled"
    # work out the filetype from the file name, else use fallback
    mime_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    
    too_big = False
    # read file against size limit and write to disk in chunks
    with open(stored_path, "wb") as f:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > app_settings["max_file_size_mb"] * 1024 * 1024:
                too_big = True
                break
            f.write(chunk)
    if too_big:
        os.remove(stored_path)
        raise HTTPException(413, f"File too large. Maximum Size: {app_settings["max_file_size_mb"]}MB")
      
  elif type == "text":
      # form uploads turn \n into \r\n to avoid extra invis chars
      text = (text or "").replace("\r\n", "\n")
      if not text.strip():
          raise HTTPException(400, "No text provided")
      if len(text) > app_settings["max_text_length"]:
          raise HTTPException(413, f"Text too long. Maximum: {app_settings["max_text_length"]} characters")
      text_content = text
      size = len(text)
      name = text[0:75]
        
  now = int(datetime.now().timestamp())
  created_at = now
  expires_at = (now + (ttl_minutes * 60))
  

  try:
    conn.execute("""
      INSERT INTO entries (id, user_id, type, name, mime_type, stored_path, text_content, size, created_at, expires_at)
      VALUES (:id, :user_id, :type, :name, :mime_type, :stored_path, :text_content, :size, :created_at, :expires_at)
    """, {
      "id": entry_id,
      "user_id": user_id,
      "type": type,
      "name": name,
      "mime_type": mime_type,
      "stored_path": stored_path,
      "text_content": text_content,
      "size": size,
      "created_at": created_at,
      "expires_at": expires_at,
    })
    conn.commit()
  
  except Exception:
    logger.exception(f"Failed to save entry: {entry_id}")
    if stored_path:
      os.remove(stored_path)
    raise
  
  username = get_username(user_id, conn)
  
  logger.info(f"Entry uploaded: {type}, {size} bytes by {username}")
  return {"id": entry_id}

@app.delete("/entries/{entry_id}", status_code=204)
def delete_entry_by_id(
  entry_id: str, 
  user_id: str = Depends(get_current_user), 
  conn: sqlite3.Connection = Depends(get_db)
) -> None:
  """Delete one of the logged-in user's entries (and its file). Raises 404 if not found."""
  entry_row = conn.execute("""
    SELECT id, type FROM entries WHERE id = ? AND user_id = ?
  """, [entry_id, user_id]).fetchone()

  if entry_row is None:
    raise HTTPException(status_code=404, detail="Entry not found")
  
  username = get_username(user_id, conn)

  # remove the file from disk; skips quietly if it's already gone
  if entry_row["type"] == "file":
    (UPLOADS_DIR / entry_id).unlink(missing_ok=True)
  
  conn.execute("DELETE FROM entries WHERE id = ?", [entry_id])
  conn.commit()
  
  logger.info(f"Entry deleted: {entry_id} ({entry_row['type']}) by {username}")
  
@app.delete("/entries", status_code=204)
def delete_entries(
  user_id: str = Depends(get_current_user), 
  conn: sqlite3.Connection = Depends(get_db)
) -> None:
  """Delete all of the logged-in user's entries and their files."""
  username = get_username(user_id, conn)
  
  files = conn.execute(
    "SELECT id FROM entries WHERE user_id = ? AND type = 'file'", [user_id]
  ).fetchall()
  
  for f in files:
    (UPLOADS_DIR / f["id"]).unlink(missing_ok=True)

  deleted = conn.execute("DELETE FROM entries WHERE user_id = ?", [user_id])
  conn.commit()

  logger.info(f"All entries deleted ({deleted.rowcount}) by {username}")

@app.put("/app-settings", status_code=204)
def put_app_settings(
  key: str = Form(...),
  value: int = Form(...),
  user_id: str = Depends(require_admin),
  conn: sqlite3.Connection = Depends(get_db)
) -> None:
  """Change one app setting (admin only).

  Args:
      key (str): the setting name, must be in APP_SETTINGS_LIMITS
      value (int): the new value, must be within that setting's limits
      user_id (str): the admin making the change
      conn (sqlite3.Connection): database connection

  Raises:
      HTTPException: 422 if the key is unknown, the value is out of bounds,
          or the default TTL would be above the max TTL
  """
  username = get_username(user_id, conn)
  
  if key not in APP_SETTINGS_LIMITS:
    logger.warning(f"Unknown setting '{key}' change attempted by {username}")
    raise HTTPException(status_code=422, detail="Setting not found")
  min_limit, max_limit = APP_SETTINGS_LIMITS[key]
  if value < min_limit or max_limit < value:
    logger.warning(f"Setting '{key}' out of bounds value {value} attempted by {username}")
    raise HTTPException(status_code=422, detail="Value out of bounds")
  
  app_settings = select_app_settings(conn)
  if key == "default_ttl_minutes" and value > app_settings["max_ttl_minutes"]:
    logger.warning(f"Setting '{key}' not allowed value {value} attempted by {username}")
    raise HTTPException(status_code=422, detail="Default TTL can't exceed max TTL")
  if key == "max_ttl_minutes" and value < app_settings["default_ttl_minutes"]:
    logger.warning(f"Setting '{key}' not allowed value {value} attempted by {username}")
    raise HTTPException(status_code=422, detail="Max TTL can't be less than default TTL")

  update_app_setting(key, value, conn)
  logger.info(f"Setting '{key}' changed to {value} by {username}")


  
  
  
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True))