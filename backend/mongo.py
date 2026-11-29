"""MongoDB connection: shared client and database exposed to the backend.

Importing this module never crashes the backend even when MongoDB is down:
MongoClient is lazy — it does not attempt a connection until the first
operation is issued.

Usage in routers:
    from mongo import mongo_db
    docs = list(mongo_db["ship_location"].find({...}))
"""

import os

from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()

MONGO_URL: str = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB: str = os.environ.get("MONGO_DB", "port_logistics_live")

# serverSelectionTimeoutMS keeps the first real operation from hanging
# indefinitely when Mongo is unreachable; 3 s is enough for a local instance.
_client: MongoClient = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)

mongo_db = _client[MONGO_DB]
