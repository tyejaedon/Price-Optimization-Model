"""Trusted-service persistence boundary for mentors, root listings and quote audits.

``InMemoryRepository`` is a process-local development/test substitute; Firestore
uses durable root collections through Firebase Admin. Neither adapter verifies
tokens: callers supply an already verified Firebase UID to ``get_mentor``. The
mentor document ID may differ from that UID; ownership is the stored ``auth_uid``
binding, never coincidental ID equality. Gateway checks of account status and
country are separate from this repository's ownership check.

Root ``service_listings`` use stable source document IDs and a ``mentor_id``
lookup key, not a nested collection or relational join. DTO validation checks
shape, not empirical provenance: trusted publishers must approve consented text,
the KES/hour peer rate and the release-matched 50D vector. Marketplace asking
rates/job budgets are not thereby verified payments or mentor earnings.

``historical_transactions`` are append-only pricing audits, not payment
settlements. Missing reads return None; authorization/validation and backend
failures must not be treated as missing records. A successful quote does not
guarantee its asynchronous audit was persisted.

See ../docs/README.md (glossary), ../docs/M11.1_Firestore_Listing_Peers.md
(ownership/provenance) and ../docs/M11.2_Pricing_Audit.md (retry/durability limits).
"""

from __future__ import annotations

import time
import threading
from abc import ABC, abstractmethod
from copy import deepcopy
from typing import Any, Dict, List, Optional

from src.api.api_contracts import ProfileDTO, ServiceListingDTO
from src.core.config import configured_firestore_database_id, validate_firestore_database_id


class RepositoryError(RuntimeError):
    """Raised when a repository operation cannot be completed."""


def _document_id(value: str, field: str, max_length: int = 200) -> None:
    if (not isinstance(value, str) or not value or value != value.strip()
            or len(value) > max_length or value in {".", ".."} or "/" in value):
        raise RepositoryError(f"valid {field} is required")


def _profile(profile_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    _document_id(profile_id, "mentor_id")
    if payload.get("profile_id", profile_id) != profile_id:
        raise RepositoryError("profile_id must match mentor document ID")
    profile = ProfileDTO.model_validate({**payload, "profile_id": profile_id}).model_dump(exclude_none=True)
    if "auth_uid" in profile:
        _document_id(profile["auth_uid"], "auth_uid", 128)
    return profile


def _listing(listing_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    _document_id(listing_id, "listing_id")
    if payload.get("listing_id", listing_id) != listing_id:
        raise RepositoryError("listing_id must match listing document ID")
    listing = ServiceListingDTO.model_validate({**payload, "listing_id": listing_id}).model_dump()
    _document_id(listing["mentor_id"], "mentor_id")
    return listing


class Repository(ABC):
    """Service/admin contract; not a client-facing authorization or payment API."""

    @abstractmethod
    def list_profiles(self, limit: int = 500) -> List[Dict[str, Any]]:
        """List mentor profiles for trusted administration, clamped to 1..1000."""
        raise NotImplementedError

    @abstractmethod
    def upsert_profile(self, profile_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Validate a mentor and retain any existing immutable ``auth_uid`` binding."""
        raise NotImplementedError

    @abstractmethod
    def delete_profile(self, profile_id: str) -> bool:
        """Delete a mentor only; this does not cascade to listings or quote audits."""
        raise NotImplementedError

    @abstractmethod
    def get_profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        """Read a mentor profile by document ID without requiring caller UID ownership."""
        raise NotImplementedError

    @abstractmethod
    def get_mentor(self, mentor_id: str, verified_uid: str) -> Optional[Dict[str, Any]]:
        """Match stored ``auth_uid`` to a caller-verified UID, or reject the read.

        Return None only for a missing mentor. This does not verify a token or
        check account status/country; those remain the protected gateway's job.
        """
        raise NotImplementedError

    @abstractmethod
    def get_mentor_by_auth_uid(self, verified_uid: str) -> Optional[Dict[str, Any]]:
        """Look up the mentor profile owned by ``verified_uid``, or return None."""
        raise NotImplementedError

    @abstractmethod
    def get_listing(self, listing_id: str) -> Optional[Dict[str, Any]]:
        """Read a root listing by its stable document ID (trusted service only)."""
        raise NotImplementedError

    @abstractmethod
    def upsert_listing(self, listing_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Validate/publish a root listing whose provenance the caller approved.

        Require an existing mentor and preserve its ownership key. Schema
        validation cannot independently verify the source rate or fitted vector.
        """
        raise NotImplementedError

    @abstractmethod
    def list_listings_for_mentor(self, mentor_id: str) -> List[Dict[str, Any]]:
        """List root service listings belonging to a mentor (trusted service only)."""
        raise NotImplementedError

    @abstractmethod
    def list_transactions(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Read persisted quote audits with a limit clamped to 1..1000, not payments."""
        raise NotImplementedError

    @abstractmethod
    def append_transaction(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Create an audit with a unique transaction_id; never replace an existing one.

        A duplicate is an error, not an update or a guarantee of retry success.
        Callers own payload construction, retry policy and failure reporting.
        """
        raise NotImplementedError

    @abstractmethod
    def list_transactions_for_uid(self, verified_uid: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Read quote audits belonging to ``verified_uid``, clamped to 1..200."""
        raise NotImplementedError

    @abstractmethod
    def get_transaction(self, transaction_id: str) -> Optional[Dict[str, Any]]:
        """Read one quote audit by transaction_id, or None if missing."""
        raise NotImplementedError

    @abstractmethod
    def append_feedback(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Persist mentor quote-outcome feedback."""
        raise NotImplementedError

    @abstractmethod
    def list_feedback(self, limit: int = 100) -> List[Dict[str, Any]]:
        """List persisted quote-outcome feedback records, clamped to 1..1000."""
        raise NotImplementedError

    @abstractmethod
    def health(self) -> str:
        """Return the adapter label, not proof of live backend connectivity."""
        raise NotImplementedError


class InMemoryRepository(Repository):
    """Process-local repository for development/tests, lost on process restart.

    Reads/returned writes are deep copies. Only transaction append/read operations
    are lock-protected; this is not a general concurrent Firestore emulator.
    """

    def __init__(self) -> None:
        self._profiles: Dict[str, Dict[str, Any]] = {}
        self._listings: Dict[str, Dict[str, Any]] = {}
        self._transactions: List[Dict[str, Any]] = []
        self._transaction_ids: set[str] = set()
        self._transaction_lock = threading.Lock()
        self._feedback: List[Dict[str, Any]] = []
        self._feedback_ids: set[str] = set()
        self._feedback_lock = threading.Lock()

    def list_profiles(self, limit: int = 500) -> List[Dict[str, Any]]:
        """Return detached copies of locally stored mentor profiles, clamped to 1..1000."""
        clamped = max(1, min(int(limit), 1000))
        return deepcopy(list(self._profiles.values())[:clamped])

    def upsert_profile(self, profile_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Replace a validated local profile, preserving its existing owner UID and uniqueness."""
        stored = _profile(profile_id, payload)
        previous = self._profiles.get(profile_id)
        if previous and previous.get("auth_uid") and previous["auth_uid"] != stored.get("auth_uid", previous["auth_uid"]):
            raise RepositoryError("mentor auth_uid cannot change")
        if previous and previous.get("auth_uid") and "auth_uid" not in stored:
            stored["auth_uid"] = previous["auth_uid"]
        if stored.get("auth_uid"):
            for other_id, other_profile in self._profiles.items():
                if other_id != profile_id and other_profile.get("auth_uid") == stored["auth_uid"]:
                    raise RepositoryError("mentor auth_uid already assigned")
        self._profiles[profile_id] = stored
        return deepcopy(stored)

    def delete_profile(self, profile_id: str) -> bool:
        """Remove a local mentor and report whether it existed; do not cascade."""
        _document_id(profile_id, "profile_id")
        return self._profiles.pop(profile_id, None) is not None

    def get_profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        """Return a copy of a profile by ID if present, otherwise None."""
        _document_id(profile_id, "profile_id")
        profile = self._profiles.get(profile_id)
        return deepcopy(profile) if profile is not None else None

    def get_mentor(self, mentor_id: str, verified_uid: str) -> Optional[Dict[str, Any]]:
        """Return a copy only for the stored owner UID; missing mentors yield None."""
        _document_id(mentor_id, "mentor_id")
        _document_id(verified_uid, "verified_uid", 128)
        profile = self._profiles.get(mentor_id)
        if profile is not None and profile.get("auth_uid") != verified_uid:
            raise RepositoryError("mentor authorization required")
        return deepcopy(profile)

    def get_mentor_by_auth_uid(self, verified_uid: str) -> Optional[Dict[str, Any]]:
        """Return the first mentor profile whose ``auth_uid`` matches ``verified_uid``."""
        _document_id(verified_uid, "verified_uid", 128)
        for profile in self._profiles.values():
            if profile.get("auth_uid") == verified_uid:
                return deepcopy(profile)
        return None

    def get_listing(self, listing_id: str) -> Optional[Dict[str, Any]]:
        """Read a detached root listing by validated ID, or None if absent."""
        _document_id(listing_id, "listing_id")
        return deepcopy(self._listings.get(listing_id))

    def upsert_listing(self, listing_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Replace a validated listing without reassigning its existing mentor."""
        stored = _listing(listing_id, payload)
        if stored["mentor_id"] not in self._profiles:
            raise RepositoryError("listing mentor does not exist")
        previous = self._listings.get(listing_id)
        if previous and previous["mentor_id"] != stored["mentor_id"]:
            raise RepositoryError("listing mentor_id cannot change")
        self._listings[listing_id] = stored
        return deepcopy(stored)

    def list_listings_for_mentor(self, mentor_id: str) -> List[Dict[str, Any]]:
        """Return copies of listings belonging to the given mentor."""
        _document_id(mentor_id, "mentor_id")
        return deepcopy([
            listing for listing in self._listings.values()
            if listing.get("mentor_id") == mentor_id
        ])

    def list_transactions(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Return copies of the latest appended audits in their insertion order."""
        with self._transaction_lock:
            return deepcopy(self._transactions[-max(1, min(int(limit), 1000)) :])

    def append_transaction(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Atomically reserve a unique ID and append a copied audit; reject duplicates."""
        stored = deepcopy(payload)
        transaction_id = stored.get("transaction_id")
        _document_id(transaction_id, "transaction_id")
        with self._transaction_lock:
            if transaction_id in self._transaction_ids:
                raise RepositoryError("transaction_id already exists")
            self._transactions.append(stored)
            self._transaction_ids.add(transaction_id)
        return deepcopy(stored)

    def list_transactions_for_uid(self, verified_uid: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Return copies of quote audits owned by ``verified_uid``."""
        _document_id(verified_uid, "verified_uid", 128)
        clamped = max(1, min(int(limit), 200))
        with self._transaction_lock:
            owned = [tx for tx in self._transactions if tx.get("auth_uid") == verified_uid]
            return deepcopy(owned[-clamped:])

    def get_transaction(self, transaction_id: str) -> Optional[Dict[str, Any]]:
        """Return a copy of the transaction matching ``transaction_id``, or None."""
        _document_id(transaction_id, "transaction_id")
        with self._transaction_lock:
            for tx in self._transactions:
                if tx.get("transaction_id") == transaction_id:
                    return deepcopy(tx)
        return None

    def append_feedback(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Append copied quote-outcome feedback; reject duplicate feedback IDs."""
        stored = deepcopy(payload)
        feedback_id = stored.get("feedback_id")
        _document_id(feedback_id, "feedback_id")
        with self._feedback_lock:
            if feedback_id in self._feedback_ids:
                raise RepositoryError("feedback_id already exists")
            self._feedback.append(stored)
            self._feedback_ids.add(feedback_id)
        return deepcopy(stored)

    def list_feedback(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Return copies of the latest quote-outcome feedback records."""
        with self._feedback_lock:
            return deepcopy(self._feedback[-max(1, min(int(limit), 1000)) :])

    def health(self) -> str:
        """Report ``memory`` without implying durable persistence."""
        return "memory"


def _is_already_exists(exc: Exception) -> bool:
    try:
        from google.api_core.exceptions import AlreadyExists
        if isinstance(exc, AlreadyExists):
            return True
    except ImportError:
        pass
    return type(exc).__name__ == "AlreadyExists"


class FirestoreRepository(Repository):
    """Lazy Firebase Admin Firestore adapter.

    The adapter uses ``firebase_admin.initialize_app()`` and Application Default
    Credentials. It never accepts or reads a service-account path itself; deployment
    should provide credentials through the platform environment.

    An injected client supports offline tests; otherwise initialization selects
    the configured database. Backend exceptions propagate from operations.
    ``last_latency_ms`` describes only the last timed call, not aggregate metrics.
    Profile/listing ownership writes and profile deletes execute inside Firestore
    transactions to prevent read-then-write races.
    """

    def __init__(self, client: Optional[Any] = None, *, database_id: Optional[str] = None) -> None:
        if client is not None:
            if database_id is not None:
                validate_firestore_database_id(database_id)
            self._client = client
            return
        selected_database = (configured_firestore_database_id() if database_id is None
                             else validate_firestore_database_id(database_id))
        try:
            import firebase_admin
            from firebase_admin import firestore
        except ImportError as exc:  # pragma: no cover - dependency-specific path
            raise RepositoryError("firebase-admin is required for FirestoreRepository") from exc
        try:
            if not firebase_admin._apps:
                firebase_admin.initialize_app()
            self._client = firestore.client(database_id=selected_database)
        except Exception as exc:  # pragma: no cover - requires cloud credentials
            raise RepositoryError("Firestore initialization failed") from exc

    def _timed(self, operation: Any) -> Any:
        started = time.perf_counter()
        try:
            return operation()
        finally:
            self.last_latency_ms = (time.perf_counter() - started) * 1000.0

    def _run_transaction(self, callback: Any) -> Any:
        transaction = self._client.transaction()
        try:
            from firebase_admin import firestore
            from google.cloud.firestore_v1.transaction import Transaction
            if isinstance(transaction, Transaction):
                return firestore.transactional(callback)(transaction)
        except ImportError:
            pass
        return callback(transaction)

    def list_profiles(self, limit: int = 500) -> List[Dict[str, Any]]:
        """Stream root ``mentors`` for trusted administration, clamped to 1..1000."""
        clamped = max(1, min(int(limit), 1000))
        query = self._client.collection("mentors").limit(clamped)
        return self._timed(lambda: [{"profile_id": doc.id, **(doc.to_dict() or {})} for doc in query.stream()])

    def upsert_profile(self, profile_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Atomically replace a validated mentor after checking owner UID immutability and uniqueness."""
        stored = _profile(profile_id, payload)
        document = self._client.collection("mentors").document(profile_id)

        def _write(transaction: Any) -> Dict[str, Any]:
            previous = document.get(transaction=transaction)
            existing = (previous.to_dict() or {}) if previous.exists else None
            if existing and existing.get("auth_uid") and existing["auth_uid"] != stored.get("auth_uid", existing["auth_uid"]):
                raise RepositoryError("mentor auth_uid cannot change")
            if existing and existing.get("auth_uid") and "auth_uid" not in stored:
                stored["auth_uid"] = existing["auth_uid"]
            if stored.get("auth_uid"):
                owners = list(
                    self._client.collection("mentors")
                    .where("auth_uid", "==", stored["auth_uid"])
                    .limit(2)
                    .stream(transaction=transaction)
                )
                for owner in owners:
                    if owner.id != profile_id:
                        raise RepositoryError("mentor auth_uid already assigned")
            transaction.set(document, stored)
            return deepcopy(stored)

        return self._timed(lambda: self._run_transaction(_write))

    def delete_profile(self, profile_id: str) -> bool:
        """Atomically delete a mentor without cascading; return whether it existed."""
        _document_id(profile_id, "profile_id")
        document = self._client.collection("mentors").document(profile_id)

        def _delete(transaction: Any) -> bool:
            snapshot = document.get(transaction=transaction)
            if not snapshot.exists:
                return False
            transaction.delete(document)
            return True

        return self._timed(lambda: self._run_transaction(_delete))

    def get_profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        """Read one mentor by document ID without UID ownership restriction."""
        _document_id(profile_id, "profile_id")
        snapshot = self._timed(lambda: self._client.collection("mentors").document(profile_id).get())
        if not snapshot.exists:
            return None
        profile = snapshot.to_dict() or {}
        return {**deepcopy(profile), "profile_id": profile_id}

    def get_mentor(self, mentor_id: str, verified_uid: str) -> Optional[Dict[str, Any]]:
        """Read one mentor and enforce stored UID ownership; propagate backend failures."""
        _document_id(mentor_id, "mentor_id")
        _document_id(verified_uid, "verified_uid", 128)
        snapshot = self._timed(lambda: self._client.collection("mentors").document(mentor_id).get())
        if not snapshot.exists:
            return None
        profile = snapshot.to_dict() or {}
        if profile.get("auth_uid") != verified_uid:
            raise RepositoryError("mentor authorization required")
        return {**deepcopy(profile), "profile_id": mentor_id}

    def get_mentor_by_auth_uid(self, verified_uid: str) -> Optional[Dict[str, Any]]:
        """Query Firestore for the mentor profile owned by ``verified_uid``."""
        _document_id(verified_uid, "verified_uid", 128)
        snapshots = self._timed(
            lambda: list(self._client.collection("mentors").where("auth_uid", "==", verified_uid).limit(1).stream()),
        )
        if not snapshots:
            return None
        snapshot = snapshots[0]
        profile = snapshot.to_dict() or {}
        return {**deepcopy(profile), "profile_id": snapshot.id}

    def get_listing(self, listing_id: str) -> Optional[Dict[str, Any]]:
        """Validate one root listing on read; return None only for a missing document."""
        _document_id(listing_id, "listing_id")
        snapshot = self._timed(lambda: self._client.collection("service_listings").document(listing_id).get())
        if not snapshot.exists:
            return None
        return _listing(listing_id, snapshot.to_dict())

    def upsert_listing(self, listing_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Atomically replace a root listing after mentor existence and stable-ownership checks."""
        stored = _listing(listing_id, payload)
        mentor_doc = self._client.collection("mentors").document(stored["mentor_id"])
        document = self._client.collection("service_listings").document(listing_id)

        def _write(transaction: Any) -> Dict[str, Any]:
            mentor = mentor_doc.get(transaction=transaction)
            if not mentor.exists:
                raise RepositoryError("listing mentor does not exist")
            previous = document.get(transaction=transaction)
            if previous.exists and (previous.to_dict() or {}).get("mentor_id") != stored["mentor_id"]:
                raise RepositoryError("listing mentor_id cannot change")
            transaction.set(document, stored)
            return deepcopy(stored)

        return self._timed(lambda: self._run_transaction(_write))

    def list_listings_for_mentor(self, mentor_id: str) -> List[Dict[str, Any]]:
        """List root service listings belonging to a mentor."""
        _document_id(mentor_id, "mentor_id")
        def _fetch() -> List[Dict[str, Any]]:
            query = self._client.collection("service_listings").where("mentor_id", "==", mentor_id)
            return [
                _listing(doc.id, {**(doc.to_dict() or {}), "listing_id": doc.id})
                for doc in query.stream()
            ]
        return self._timed(_fetch)

    def list_transactions(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Read the latest clamped audits ordered chronologically."""
        clamped = max(1, min(int(limit), 1000))
        query = (
            self._client.collection("historical_transactions")
            .order_by("executed_at", direction="DESCENDING")
            .limit(clamped)
        )
        return self._timed(
            lambda: list(reversed([{"transaction_id": doc.id, **(doc.to_dict() or {})} for doc in query.stream()]))
        )

    def append_transaction(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Use Firestore create-only semantics; duplicate IDs raise RepositoryError."""
        transaction_id = payload.get("transaction_id")
        _document_id(transaction_id, "transaction_id")
        # create(), unlike set(), cannot overwrite an earlier audit on retry.
        try:
            self._timed(lambda: self._client.collection("historical_transactions").document(transaction_id).create(payload))
        except Exception as exc:
            if _is_already_exists(exc):
                raise RepositoryError("transaction_id already exists") from exc
            raise
        return deepcopy(payload)

    def list_transactions_for_uid(self, verified_uid: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Read the latest quote audits owned by ``verified_uid`` ordered chronologically."""
        _document_id(verified_uid, "verified_uid", 128)
        clamped = max(1, min(int(limit), 200))
        query = (
            self._client.collection("historical_transactions")
            .where("auth_uid", "==", verified_uid)
            .order_by("executed_at", direction="DESCENDING")
            .limit(clamped)
        )
        return self._timed(
            lambda: list(reversed([{"transaction_id": doc.id, **(doc.to_dict() or {})} for doc in query.stream()]))
        )

    def get_transaction(self, transaction_id: str) -> Optional[Dict[str, Any]]:
        """Read one quote audit by transaction_id, or None if missing."""
        _document_id(transaction_id, "transaction_id")
        snapshot = self._timed(lambda: self._client.collection("historical_transactions").document(transaction_id).get())
        if not snapshot.exists:
            return None
        return {"transaction_id": snapshot.id, **(snapshot.to_dict() or {})}

    def append_feedback(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Persist quote-outcome feedback into ``quote_feedback``; duplicates raise RepositoryError."""
        feedback_id = payload.get("feedback_id")
        _document_id(feedback_id, "feedback_id")
        try:
            self._timed(lambda: self._client.collection("quote_feedback").document(feedback_id).create(payload))
        except Exception as exc:
            if _is_already_exists(exc):
                raise RepositoryError("feedback_id already exists") from exc
            raise
        return deepcopy(payload)

    def list_feedback(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Read the latest clamped feedback records ordered chronologically."""
        clamped = max(1, min(int(limit), 1000))
        query = (
            self._client.collection("quote_feedback")
            .order_by("submitted_at", direction="DESCENDING")
            .limit(clamped)
        )
        return self._timed(
            lambda: list(reversed([{"feedback_id": doc.id, **(doc.to_dict() or {})} for doc in query.stream()]))
        )

    def health(self) -> str:
        """Report ``firestore``; use probe_readiness for a live connectivity check."""
        return "firestore"

    def probe_readiness(self) -> bool:
        """Verify the configured Firestore backend is reachable without writing data."""
        self._client.collection("mentors").limit(1).get(timeout=3)
        return True
