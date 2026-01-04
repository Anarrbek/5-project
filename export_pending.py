import csv
import json
import os
from pathlib import Path

PENDING_FILE = "pending_contacts.jsonl"
EXPORTED_FILE = "exported_contacts.jsonl"
OUT_CSV = "pending_export.csv"

if not Path(PENDING_FILE).exists():
    print("No pending file found.")
    exit(0)

rows = []
with open(PENDING_FILE, "r", encoding="utf-8") as f:
    lines = [l for l in f.readlines() if l.strip()]

for line in lines:
    try:
        data = json.loads(line)
    except Exception:
        continue
    rows.append({
        "timestamp": data.get("timestamp"),
        "user_id": data.get("user_id"),
        "name": data.get("name"),
        "phone": data.get("phone"),
    })

if not rows:
    print("No rows to export.")
    exit(0)

with open(OUT_CSV, "w", newline="", encoding="utf-8") as csvfile:
    writer = csv.DictWriter(csvfile, fieldnames=["timestamp", "user_id", "name", "phone"])
    writer.writeheader()
    for r in rows:
        writer.writerow(r)

# Append exported lines to exported file
with open(EXPORTED_FILE, "a", encoding="utf-8") as ef:
    for line in lines:
        ef.write(line)

# Remove pending file
os.remove(PENDING_FILE)

print(f"Exported {len(rows)} rows to {OUT_CSV}")
