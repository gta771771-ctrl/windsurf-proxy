from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
import httpx
import time
import os
import sqlite3
from contextlib import closing

app = FastAPI(title="WindsurfAPI 中转服务（带SQLite）")

# ====================== 配置项 ======================
WINDSURF_API_URL = os.getenv("WINDSURF_API_URL", "https://windsurfapi-mbet.onrender.com/v1")
WINDSURF_API_KEY = os.getenv("WINDSURF_API_KEY", "sk-api-6220099")
ADMIN_KEY = os.getenv("ADMIN_KEY", "admin-secret-key-123456")
DB_PATH = "users.db"

# ====================== 数据库初始化 ======================
def init_db():
    with closing(sqlite3.connect(DB_PATH)) as conn:
        with closing(conn.cursor()) as cur:
            cur.execute('''
                CREATE TABLE IF NOT EXISTS users (
                    key TEXT PRIMARY KEY,
                    quota INTEGER NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0,
                    expire INTEGER NOT NULL DEFAULT 0
                )
            ''')
            conn.commit()

# 启动时初始化数据库
init_db()

class ChatRequest(BaseModel):
    model: str
    messages: list
    temperature: float = 0.7
    stream: bool = False

# ====================== 基础转发接口 ======================
@app.post("/v1/chat/completions")
async def chat_completions(request: ChatRequest, authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized: Missing token")
    
    user_key = authorization.split("Bearer ")[1].strip()

    # 从数据库验证用户
    with closing(sqlite3.connect(DB_PATH)) as conn:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT quota, used, expire FROM users WHERE key = ?", (user_key,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=401, detail="Unauthorized: Invalid token")
            quota, used, expire = row

    # 检查状态
    if expire != 0 and time.time() > expire:
        raise HTTPException(status_code=403, detail="Quota expired")
    if used >= quota:
        raise HTTPException(status_code=429, detail="Quota exceeded")

    # 转发请求
    async with httpx.AsyncClient(timeout=120) as client:
        try:
            response = await client.post(
                f"{WINDSURF_API_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {WINDSURF_API_KEY}",
                    "Content-Type": "application/json"
                },
                json=request.dict()
            )
            response.raise_for_status()
        except httpx.HTTPError as e:
            raise HTTPException(status_code=503, detail=f"Upstream service error: {str(e)}")

    # 更新用量
    with closing(sqlite3.connect(DB_PATH)) as conn:
        with closing(conn.cursor()) as cur:
            cur.execute("UPDATE users SET used = used + 1 WHERE key = ?", (user_key,))
            conn.commit()

    return response.json()

@app.get("/v1/models")
async def list_models(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized: Missing token")
    
    user_key = authorization.split("Bearer ")[1].strip()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT 1 FROM users WHERE key = ?", (user_key,))
            if not cur.fetchone():
                raise HTTPException(status_code=401, detail="Unauthorized: Invalid token")

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            f"{WINDSURF_API_URL}/models",
            headers={"Authorization": f"Bearer {WINDSURF_API_KEY}"}
        )
        response.raise_for_status()
    return response.json()

# ====================== 管理员接口 ======================
@app.post("/admin/add-user")
async def add_user(
    key: str, 
    quota: int, 
    days: int = 30,
    admin_auth: str = Header(None)
):
    if admin_auth != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="Admin auth required")
    
    expire_time = 0
    if days > 0:
        expire_time = int(time.time()) + days * 24 * 60 * 60

    try:
        with closing(sqlite3.connect(DB_PATH)) as conn:
            with closing(conn.cursor()) as cur:
                cur.execute('''
                    INSERT INTO users (key, quota, used, expire)
                    VALUES (?, ?, 0, ?)
                ''', (key, quota, expire_time))
                conn.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="User key already exists")

    return {"status": "success", "message": f"User {key} added with {quota} quota"}

@app.get("/admin/users")
async def list_users(admin_auth: str = Header(None)):
    if admin_auth != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="Admin auth required")
    
    with closing(sqlite3.connect(DB_PATH)) as conn:
        with closing(conn.cursor()) as cur:
            cur.execute("SELECT key, quota, used, expire FROM users")
            rows = cur.fetchall()
    
    return {
        row[0]: {
            "quota": row[1],
            "used": row[2],
            "expire": row[3]
        } for row in rows
    }

# ====================== 健康检查 ======================
@app.get("/health")
async def health():
    return {"status": "ok"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=8000)