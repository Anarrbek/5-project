from fastapi import FastAPI, HTTPException
from typing import List
import json
import os
from pathlib import Path

app = FastAPI()
PROMOS_JSON = os.getenv("PROMOS_JSON", "./promos.json")
PENDING_FILE = "pending_contacts.jsonl"

@app.get("/promos", response_model=List[dict])
async def get_promos():
    try:
        with open(PROMOS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/health")
async def health():
    pending = 0
    try:
        if Path(PENDING_FILE).exists():
            with open(PENDING_FILE, "r", encoding="utf-8") as f:
                pending = sum(1 for _ in f)
    except Exception:
        pending = -1
    return {"status": "ok", "pending": pending}

