import copy
import os
import uuid
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv

from config.log.logger import logger

load_dotenv()

MONGODB_URI = (os.getenv("MONGODB_URI") or "").strip()
MONGODB_DB_NAME = (os.getenv("MONGODB_DB_NAME") or "afterphive").strip()
ENVIRONMENT = (os.getenv("ENVIRONMENT") or "development").strip().lower()


def _match_condition(doc_val: Any, cond: Any) -> bool:
    if isinstance(cond, dict):
        for op, expected in cond.items():
            if op == "$in":
                if isinstance(doc_val, list):
                    if not any(item in expected for item in doc_val):
                        return False
                elif doc_val not in expected:
                    return False
            elif op == "$nin":
                if isinstance(doc_val, list):
                    if any(item in expected for item in doc_val):
                        return False
                elif doc_val in expected:
                    return False
            elif op == "$ne":
                if doc_val == expected:
                    return False
            elif op == "$gt":
                if doc_val is None or not (doc_val > expected):
                    return False
            elif op == "$gte":
                if doc_val is None or not (doc_val >= expected):
                    return False
            elif op == "$lt":
                if doc_val is None or not (doc_val < expected):
                    return False
            elif op == "$lte":
                if doc_val is None or not (doc_val <= expected):
                    return False
            elif op == "$exists":
                exists = doc_val is not None
                if exists != bool(expected):
                    return False
            else:
                return False
        return True

    if isinstance(doc_val, list) and not isinstance(cond, list):
        return cond in doc_val
    return doc_val == cond


def _matches_query(doc: Dict[str, Any], query: Optional[Dict[str, Any]]) -> bool:
    if not query:
        return True
    for key, cond in query.items():
        if key == "$or":
            if not any(_matches_query(doc, sub) for sub in cond):
                return False
        elif key == "$and":
            if not all(_matches_query(doc, sub) for sub in cond):
                return False
        else:
            # Support dotted paths one level deep (e.g. "plan.hobby")
            if "." in key:
                parts = key.split(".")
                cur: Any = doc
                for p in parts:
                    if isinstance(cur, dict):
                        cur = cur.get(p)
                    else:
                        cur = None
                        break
                if not _match_condition(cur, cond):
                    return False
            else:
                if not _match_condition(doc.get(key), cond):
                    return False
    return True


class _InMemoryCursor:
    """Async Motor-compatible cursor used when running in-memory (tests / zero-config local dev)."""

    def __init__(self, docs: List[Dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, key_or_list: Any, direction: int = 1) -> "_InMemoryCursor":
        def _sort_key(doc: Dict[str, Any], k: str) -> Any:
            val = doc.get(k)
            if val is None:
                return (0, "", "")
            if isinstance(val, (int, float, bool)):
                return (1, "num", float(val))
            return (1, type(val).__name__, str(val))

        if isinstance(key_or_list, list):
            for key, dir_val in reversed(key_or_list):
                self._docs.sort(
                    key=lambda d, k=key: _sort_key(d, k),
                    reverse=(dir_val < 0),
                )
        else:
            self._docs.sort(
                key=lambda d: _sort_key(d, key_or_list),
                reverse=(direction < 0),
            )
        return self

    def skip(self, count: int) -> "_InMemoryCursor":
        self._docs = self._docs[count:]
        return self

    def limit(self, count: int) -> "_InMemoryCursor":
        if count > 0:
            self._docs = self._docs[:count]
        return self

    async def to_list(self, length: Optional[int] = None) -> List[Dict[str, Any]]:
        if length is None:
            return list(self._docs)
        return list(self._docs[:length])


class InMemoryAsyncCollection:
    """Motor-compatible async collection fallback for instant local dev and tests."""

    def __init__(self) -> None:
        self._docs: List[Dict[str, Any]] = []
        self._unique_indexes: List[List[str]] = [["_id"]]

    @staticmethod
    def _project(doc: Dict[str, Any], projection: Optional[Dict[str, int]]) -> Dict[str, Any]:
        result = copy.deepcopy(doc)
        if projection:
            include_keys = [k for k, v in projection.items() if v == 1 and k != "_id"]
            if include_keys:
                filtered = {k: result[k] for k in include_keys if k in result}
                if projection.get("_id", 1) != 0 and "_id" in result:
                    filtered["_id"] = result["_id"]
                return filtered
            for key, flag in projection.items():
                if flag == 0:
                    result.pop(key, None)
        return result

    async def create_index(self, keys: Any, *args: Any, **kwargs: Any) -> str:
        if kwargs.get("unique"):
            if isinstance(keys, str):
                fields = [keys]
            elif isinstance(keys, list):
                fields = [str(k[0]) if isinstance(k, tuple) else str(k) for k in keys]
            else:
                fields = []
            if fields and fields not in self._unique_indexes:
                self._unique_indexes.append(fields)
        return "in_memory_idx"

    @staticmethod
    def _extract_dotted(doc: Dict[str, Any], key: str) -> Any:
        if "." not in key:
            return doc.get(key)
        cur: Any = doc
        for part in key.split("."):
            if isinstance(cur, dict):
                cur = cur.get(part)
            else:
                return None
        return cur

    def _check_unique_constraints(self, candidate: Dict[str, Any], ignore_doc: Optional[Dict[str, Any]] = None) -> None:
        for fields in self._unique_indexes:
            vals = [self._extract_dotted(candidate, f) for f in fields]
            if any(v is None for v in vals):
                continue
            for existing in self._docs:
                if existing is ignore_doc:
                    continue
                if [self._extract_dotted(existing, f) for f in fields] == vals:
                    raise ValueError(f"E11000 duplicate key error on {fields}: {vals}")

    async def count_documents(self, query: Optional[Dict[str, Any]] = None) -> int:
        return sum(1 for doc in self._docs if _matches_query(doc, query))

    async def find_one(
        self,
        query: Dict[str, Any],
        projection: Optional[Dict[str, int]] = None,
        session: Any = None,
    ) -> Optional[Dict[str, Any]]:
        for doc in self._docs:
            if _matches_query(doc, query):
                return self._project(doc, projection)
        return None

    def find(
        self,
        query: Optional[Dict[str, Any]] = None,
        projection: Optional[Dict[str, int]] = None,
    ) -> _InMemoryCursor:
        matched = [
            self._project(doc, projection)
            for doc in self._docs
            if _matches_query(doc, query)
        ]
        return _InMemoryCursor(matched)

    async def insert_one(self, document: Dict[str, Any], session: Any = None) -> SimpleNamespace:
        stored = copy.deepcopy(document)
        stored.setdefault("_id", uuid.uuid4().hex[:24])
        self._check_unique_constraints(stored)
        self._docs.append(stored)
        document["_id"] = stored["_id"]
        return SimpleNamespace(inserted_id=stored["_id"])

    async def insert_many(self, documents: List[Dict[str, Any]]) -> SimpleNamespace:
        ids = []
        for doc in documents:
            res = await self.insert_one(doc)
            ids.append(res.inserted_id)
        return SimpleNamespace(inserted_ids=ids)

    @staticmethod
    def _resolve_parent(doc: Dict[str, Any], dotted_key: str, create: bool = True) -> tuple[Optional[Dict[str, Any]], str]:
        if "." not in dotted_key:
            return doc, dotted_key
        parts = dotted_key.split(".")
        target: Any = doc
        for p in parts[:-1]:
            if not isinstance(target, dict):
                return None, parts[-1]
            if p not in target or not isinstance(target[p], dict):
                if not create:
                    return None, parts[-1]
                target[p] = {}
            target = target[p]
        return target, parts[-1]

    def _apply_update(self, doc: Dict[str, Any], update: Dict[str, Any], is_insert: bool = False) -> None:
        if is_insert and "$setOnInsert" in update:
            for k, v in update["$setOnInsert"].items():
                parent, leaf = self._resolve_parent(doc, k, create=True)
                if parent is not None:
                    parent[leaf] = copy.deepcopy(v)
        if "$set" in update:
            for k, v in update["$set"].items():
                parent, leaf = self._resolve_parent(doc, k, create=True)
                if parent is not None:
                    parent[leaf] = copy.deepcopy(v)
        if "$unset" in update:
            for k in update["$unset"].keys():
                parent, leaf = self._resolve_parent(doc, k, create=False)
                if parent is not None:
                    parent.pop(leaf, None)
        if "$inc" in update:
            for k, delta in update["$inc"].items():
                parent, leaf = self._resolve_parent(doc, k, create=True)
                if parent is not None:
                    parent[leaf] = parent.get(leaf, 0) + delta
        if "$addToSet" in update:
            for k, val in update["$addToSet"].items():
                parent, leaf = self._resolve_parent(doc, k, create=True)
                if parent is None:
                    continue
                arr = parent.setdefault(leaf, [])
                if isinstance(val, dict) and "$each" in val:
                    for item in val["$each"]:
                        if item not in arr:
                            arr.append(copy.deepcopy(item))
                elif val not in arr:
                    arr.append(copy.deepcopy(val))
        if "$push" in update:
            for k, val in update["$push"].items():
                parent, leaf = self._resolve_parent(doc, k, create=True)
                if parent is not None:
                    arr = parent.setdefault(leaf, [])
                    arr.append(copy.deepcopy(val))
        if "$pull" in update:
            for k, val in update["$pull"].items():
                parent, leaf = self._resolve_parent(doc, k, create=False)
                if parent is not None and leaf in parent and isinstance(parent[leaf], list):
                    parent[leaf] = [x for x in parent[leaf] if x != val]

    async def update_one(
        self,
        query: Dict[str, Any],
        update: Dict[str, Any],
        upsert: bool = False,
        session: Any = None,
    ) -> SimpleNamespace:
        for doc in self._docs:
            if _matches_query(doc, query):
                self._apply_update(doc, update, is_insert=False)
                return SimpleNamespace(matched_count=1, modified_count=1, upserted_id=None)
        if upsert:
            new_doc: Dict[str, Any] = {
                k: copy.deepcopy(v)
                for k, v in query.items()
                if not k.startswith("$") and not isinstance(v, dict)
            }
            self._apply_update(new_doc, update, is_insert=True)
            new_doc.setdefault("_id", uuid.uuid4().hex[:24])
            self._check_unique_constraints(new_doc)
            self._docs.append(new_doc)
            return SimpleNamespace(matched_count=0, modified_count=0, upserted_id=new_doc["_id"])
        return SimpleNamespace(matched_count=0, modified_count=0, upserted_id=None)

    async def update_many(
        self,
        query: Dict[str, Any],
        update: Dict[str, Any],
    ) -> SimpleNamespace:
        matched = 0
        for doc in self._docs:
            if _matches_query(doc, query):
                self._apply_update(doc, update, is_insert=False)
                matched += 1
        return SimpleNamespace(matched_count=matched, modified_count=matched)

    async def find_one_and_update(
        self,
        query: Dict[str, Any],
        update: Dict[str, Any],
        upsert: bool = False,
        return_document: Any = False,
    ) -> Optional[Dict[str, Any]]:
        for doc in self._docs:
            if _matches_query(doc, query):
                before = copy.deepcopy(doc)
                self._apply_update(doc, update, is_insert=False)
                return copy.deepcopy(doc) if return_document else before
        if upsert:
            new_doc: Dict[str, Any] = {
                k: copy.deepcopy(v)
                for k, v in query.items()
                if not k.startswith("$") and not isinstance(v, dict)
            }
            self._apply_update(new_doc, update, is_insert=True)
            new_doc.setdefault("_id", uuid.uuid4().hex[:24])
            self._check_unique_constraints(new_doc)
            self._docs.append(new_doc)
            return copy.deepcopy(new_doc) if return_document else None
        return None

    async def delete_one(self, query: Dict[str, Any]) -> SimpleNamespace:
        for idx, doc in enumerate(self._docs):
            if _matches_query(doc, query):
                self._docs.pop(idx)
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    async def delete_many(self, query: Dict[str, Any]) -> SimpleNamespace:
        before = len(self._docs)
        self._docs = [d for d in self._docs if not _matches_query(d, query)]
        return SimpleNamespace(deleted_count=before - len(self._docs))


class _InMemoryDatabase:
    def __init__(self) -> None:
        self._collections: Dict[str, InMemoryAsyncCollection] = {}

    def __getitem__(self, name: str) -> InMemoryAsyncCollection:
        if name not in self._collections:
            self._collections[name] = InMemoryAsyncCollection()
        return self._collections[name]


def _can_connect_local_mongo(uri: str) -> bool:
    """In development, quickly check if a localhost MongoDB is reachable so local runs never hang."""
    if ENVIRONMENT == "production":
        return True
    if "localhost" not in uri and "127.0.0.1" not in uri:
        return True
    import socket

    host = "127.0.0.1"
    port = 27017
    try:
        after_scheme = uri.split("://", 1)[-1].split("/", 1)[0].split("@")[-1]
        if ":" in after_scheme:
            h, p = after_scheme.split(":", 1)
            host = h or host
            port = int(p)
    except Exception:
        pass
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


USING_MONGODB = bool(
    MONGODB_URI
    and MONGODB_URI.lower() != "memory"
    and _can_connect_local_mongo(MONGODB_URI)
)

_IS_PROD_ENV = (os.getenv("ENVIRONMENT") or "development").strip().lower() == "production"

if USING_MONGODB:
    from motor.motor_asyncio import AsyncIOMotorClient

    async_mongo_client = AsyncIOMotorClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
    afterphive_db = async_mongo_client[MONGODB_DB_NAME]
elif _IS_PROD_ENV:
    raise RuntimeError(
        "MONGODB_URI must be set to a valid MongoDB cluster when ENVIRONMENT=production."
    )
else:
    async_mongo_client = None
    afterphive_db = _InMemoryDatabase()
    logger.warning(
        "Running AfterPhive with in-memory storage (MONGODB_URI unset, 'memory', or local mongod offline). "
        "Set MONGODB_URI to a free MongoDB Atlas cluster on Render for persistent storage."
    )

# Keep backward-compatible alias
screener_db = afterphive_db

# Collections
users_collection = afterphive_db["users"]
deleted_users_collection = afterphive_db["deleted_users"]
swipes_collection = afterphive_db["swipes"]
matches_collection = afterphive_db["matches"]
conversations_collection = afterphive_db["conversations"]
messages_collection = afterphive_db["messages"]
reports_collection = afterphive_db["reports"]
blocks_collection = afterphive_db["blocks"]
group_invites_collection = afterphive_db["group_invites"]
password_resets_collection = afterphive_db["password_resets"]
vouch_events_collection = afterphive_db["vouch_events"]

# Legacy collections kept for MojoAuth backward compatibility
community_membership_collection = afterphive_db["community_membership"]
community_collection = afterphive_db["community"]
