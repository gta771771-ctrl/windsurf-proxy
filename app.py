from fastapi import FastAPI, Header, HTTPException
import httpx
import sqlite3
import time
import os

app = FastAPI()

# 配置项（和环境变量保持一致）
WINDSURF_API_URL = os.getenv("WINDSURF_API_URL", "https://windsurfapi-mbet.onrender.com/v1")
WINDSURF_API_KEY = os.getenv("WINDSURF_API_KEY", "sk-api-6220099")
ADMIN_KEY = os.getenv("ADMIN_KEY", "admin123")
DB_PATH = "users.db"

# 初始化数据库
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users
                 (key TEXT PRIMARY KEY, quota INTEGER, used INTEGER, expire INTEGER)''')
    conn.commit()
    conn.close()

init_db()

# 健康检查接口（必须保留）
@app.get("/health")
def health():
    return {"status": "ok"}

# 模型列表接口
@app.get("/v1/models")
async def models(authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")
    user_key = authorization.split("Bearer ")[1]
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT 1 FROM users WHERE key = ?", (user_key,))
    if not c.fetchone():
        conn.close()
        raise HTTPException(status_code=401, detail="Unauthorized")
    conn.close()

    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{WINDSURF_API_URL}/models",
            headers={"Authorization": f"Bearer {WINDSURF_API_KEY}"}
        )
        return resp.json()

# 对话接口
@app.post("/v1/chat/completions")
async def chat(data: dict, authorization: str = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")
    user_key = authorization.split("Bearer ")[1]
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT quota, used, expire FROM users WHERE key = ?", (user_key,))
    row = c.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=401, detail="Unauthorized")
    quota, used, expire = row
    
    if expire != 0 and time.time() > expire:
        conn.close()
        raise HTTPException(status_code=403, detail="Quota expired")
    if used >= quota:
        conn.close()
        raise HTTPException(status_code=429, detail="Quota exceeded")

    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(
            f"{WINDSURF_API_URL}/chat/completions",
            headers={"Authorization": f"Bearer {WINDSURF_API_KEY}"},
            json=data
        )
    
    c.execute("UPDATE users SET used = used + 1 WHERE key = ?", (user_key,))
    conn.commit()
    conn.close()
    return resp.json()

# 管理员添加用户接口
@app.post("/admin/add-user")
def add_user(key: str, quota: int, days: int = 30, admin_auth: str = Header(None)):
    if admin_auth != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="Admin auth required")
    
    expire_time = 0
    if days > 0:
        expire_time = int(time.time()) + days * 24 * 60 * 60

    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute(
            "INSERT INTO users (key, quota, used, expire) VALUES (?, ?, 0, ?)",
            (key, quota, expire_time)
        )
        conn.commit()
        conn.close()
        return {"status": "success", "message": f"User {key} added"}
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="User key already exists")
