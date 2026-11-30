"""FastAPI service, with an unauthenticated local entrypoint and injectable gateway.

``src.serve:app`` is for local use: it has no pricing token verifier, defaults to
in-memory storage, and may be unready until a trusted model bundle is provided.
Deployments should use ``src.deployment:app``, which injects Firebase verification,
Firestore, a readiness probe, and an independently pinned artifact manifest digest.
See ``docs/README.md`` (#123) for introductory definitions.
"""

from __future__ import annotations

import hmac
import json
import logging
import math
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Literal, Optional, cast
from uuid import uuid4

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.middleware.cors import CORSMiddleware

from src.core.artifact_contract import ARTIFACT_FILES, MANIFEST_NAME, verify_manifest
from src.engine.platform_price import register_platform_price
from src.api.api_contracts import (
    ArtifactStatusDTO,
    CanonicalPredictionResultDTO,
    CanonicalPricingQueryDTO,
    DriftSummaryDTO,
    GridSearchConfigDTO,
    HealthResponseDTO,
    HealthStatusDTO,
    MetadataResponseDTO,
    MetricsResponseDTO,
    PredictionResultDTO,
    PricingQueryDTO,
    ProfileDTO,
    QuoteFeedbackDTO,
    QuoteFeedbackRequestDTO,
    RetrainResponseDTO,
    SelfListingDTO,
    SelfListingUpsertDTO,
    SelfProfileDTO,
    SelfProfileUpsertDTO,
)
from src.engine.interval_synthesizer import FloorExceedsCeilingError, synthesize_corridor
from src.api.mlops_service import MLOpsService
from src.data.ingest_multisource import SUPPORTED_INDUSTRY_PARTITIONS, map_industry_partition
from src.engine.macro_arbitrage import (
    DEFAULT_BUNDLED_MACRO_LOOKUP,
    DEFAULT_FEATURE_NAMES,
    DEFAULT_INFERENCE_CONFIG_ARTIFACT,
    DEFAULT_MACRO_LOOKUP,
    HYBRID_VECTOR_DIMENSIONS,
    TEXT_VECTOR_DIMENSIONS,
    ContinuousMetadataNormalizer,
    fuse_coordinates,
)
from src.nlp.nlp_pipeline import TextFeatureReducer, ensure_text_dimensions
from src.core.observability import MetricsRegistry
from src.api.repository import InMemoryRepository, Repository, RepositoryError
from src.engine.spatial_engine import DomainPartitionedKDTreeIndexer
from src.engine.tariff_evaluator import DEFAULT_MPESA_TARIFF_CSV, MpesaTariffEvaluator, TariffUnavailableError

InferenceCallable = Callable[[PricingQueryDTO], Dict[str, Any] | PredictionResultDTO]
logger = logging.getLogger(__name__)


def _append_pricing_audit(repository: Repository, metrics: MetricsRegistry, payload: Dict[str, Any]) -> None:
    """Try a create-only write twice; never let a background exception disappear."""
    try:
        with metrics.timer("audit.persist"):
            for attempt in range(2):
                try:
                    with metrics.timer("database.append_transaction"):
                        repository.append_transaction(payload)
                    return
                except Exception:
                    if attempt == 1:
                        raise
    except Exception as exc:
        # Exception messages and tracebacks may contain credentials or profile text.
        logger.error("pricing audit not persisted transaction_id=%s attempts=2 error_type=%s",
                     payload["transaction_id"], type(exc).__name__)


class ServiceDependencies:
    def __init__(
        self,
        repository: Repository,
        mlops: MLOpsService,
        metrics: MetricsRegistry,
        inference: InferenceCallable,
        admin_token: Optional[str],
    ) -> None:
        self.repository = repository
        self.mlops = mlops
        self.metrics = metrics
        self.inference = inference
        self.admin_token = admin_token


class InferenceRuntime:
    """Loads a pinned inference bundle once at startup and serves pricing predictions.

    The separately trusted manifest digest is checked before joblib artifacts are
    loaded. A failed load leaves the runtime unready; it does not substitute a model.
    """

    def __init__(self, artifact_dir: str, macro_lookup_path: str, tariff_csv_path: str, firestore_enabled: bool = False,
                 trusted_manifest_sha256: Optional[str] = None, trusted_tariff_sha256: Optional[str] = None) -> None:
        self.artifact_dir = artifact_dir
        self.macro_lookup_path = macro_lookup_path
        self.tariff_csv_path = tariff_csv_path
        self.firestore_enabled = firestore_enabled
        self.reducer: Optional[TextFeatureReducer] = None
        self.metadata_normalizer: Optional[ContinuousMetadataNormalizer] = None
        self.spatial_indexer: Optional[DomainPartitionedKDTreeIndexer] = None
        self.tariff_evaluator: Optional[MpesaTariffEvaluator] = None
        self.load_error: Optional[str] = None
        self.inference_config: Optional[Dict[str, Any]] = None
        self.trusted_manifest_sha256 = trusted_manifest_sha256
        self.trusted_tariff_sha256 = trusted_tariff_sha256
        self.manifest: Optional[Dict[str, Any]] = None

    @property
    def models_loaded(self) -> bool:
        return self.manifest is not None and self.inference_config is not None and all(component is not None for component in (self.reducer, self.metadata_normalizer, self.spatial_indexer, self.tariff_evaluator))

    @property
    def database_status(self) -> Literal["firestore", "unconfigured", "unavailable"]:
        if not self.firestore_enabled:
            return "unconfigured"
        try:
            import firebase_admin  # noqa: F401
        except ImportError:
            return "unavailable"
        return "firestore"

    def load(self) -> None:
        """Verify pins/schema, then load frozen components or retain an unready error.

        The bundled macro lookup is authoritative for inference; this does not
        fetch data, retrain, or promote the export's exploratory approval status.
        """
        try:
            manifest = verify_manifest(self.artifact_dir, self.trusted_manifest_sha256)
            with open(os.path.join(self.artifact_dir, DEFAULT_INFERENCE_CONFIG_ARTIFACT), encoding="utf-8") as handle:
                config = json.load(handle)
            if (
                config["version"] != 1
                or config["text_dimensions"] != TEXT_VECTOR_DIMENSIONS
                or config["metadata_features"] != list(DEFAULT_FEATURE_NAMES)
            ):
                raise ValueError("Incompatible inference feature schema.")
            if (
                type(config["k_neighbors"]) is not int or config["k_neighbors"] < 1
                or type(config["idw_epsilon"]) not in (int, float)
                or not math.isfinite(config["idw_epsilon"])
                or not (0 < config["idw_epsilon"] <= 1)
            ):
                raise ValueError("Invalid inference KNN configuration.")
            if not all(
                type(config[key]) in (int, float) and math.isfinite(config[key]) and config[key] >= 0
                for key in ("text_weight", "metadata_weight")
            ):
                raise ValueError("Invalid inference feature weights.")
            if not isinstance(config["partition_density"], dict) or not all(
                type(value) in (int, float) and math.isfinite(value) and value >= 0
                for value in config["partition_density"].values()
            ):
                raise ValueError("Missing partition density mapping.")
            if (manifest["query_policy"] != {key: config[key] for key in ("k_neighbors", "idw_epsilon", "text_weight", "metadata_weight")}
                or manifest["partition_policy"] != {key: config[key] for key in ("minimum_partition_size", "fallback_partition", "allow_fallback", "partition_density")}):
                raise ValueError("Incompatible manifest query or partition policy")
            if (type(config["minimum_partition_size"]) is not int or config["minimum_partition_size"] < 1
                or type(config["allow_fallback"]) is not bool
                or config["fallback_partition"] not in SUPPORTED_INDUSTRY_PARTITIONS):
                raise ValueError("Invalid partition policy")
            macro_path = os.path.join(self.artifact_dir, DEFAULT_BUNDLED_MACRO_LOOKUP)
            self.reducer = TextFeatureReducer.load_artifacts(self.artifact_dir)
            if self.reducer.n_components_requested != TEXT_VECTOR_DIMENSIONS or self.reducer.reducer.n_components > TEXT_VECTOR_DIMENSIONS:
                raise ValueError("Incompatible fitted text dimensions.")
            self.metadata_normalizer = ContinuousMetadataNormalizer.load_artifacts(self.artifact_dir, macro_lookup_path=macro_path)
            self.spatial_indexer = DomainPartitionedKDTreeIndexer.load_artifacts(self.artifact_dir)
            if (
                self.spatial_indexer.hybrid_dimensions != HYBRID_VECTOR_DIMENSIONS
                or not self.spatial_indexer.partition_verified_rates
                or not set(self.spatial_indexer.active_partitions()).issubset(config["partition_density"])
                or set(self.spatial_indexer.partition_counts) != set(self.spatial_indexer.active_partitions())
                or set(self.spatial_indexer.partition_verified_rates) != set(self.spatial_indexer.active_partitions())
                or self.spatial_indexer.minimum_partition_size != config["minimum_partition_size"]
                or self.spatial_indexer.fallback_partition != config["fallback_partition"]
                or any(len(self.spatial_indexer.partition_verified_rates[key]) != count
                       or len(self.spatial_indexer.partition_row_indices[key]) != count
                       for key, count in self.spatial_indexer.partition_counts.items())
                or set(self.spatial_indexer.partition_listing_ids) != set(self.spatial_indexer.partition_job_titles)
                or any(key not in self.spatial_indexer.partition_counts
                       or len(ids) != self.spatial_indexer.partition_counts[key]
                       or len(self.spatial_indexer.partition_job_titles[key]) != len(ids)
                       for key, ids in self.spatial_indexer.partition_listing_ids.items())
            ):
                raise ValueError("Incompatible inference KD-Tree artifact.")
            self.tariff_evaluator = MpesaTariffEvaluator.from_csv(self.tariff_csv_path, self.trusted_tariff_sha256)
            self.inference_config = config
            self.manifest = manifest
            self.load_error = None
        except Exception as exc:
            self.reducer = None
            self.metadata_normalizer = None
            self.spatial_indexer = None
            self.tariff_evaluator = None
            self.inference_config = None
            self.manifest = None
            # Do not expose absolute paths, pickle contents or exception payloads via health.
            if isinstance(exc, FileNotFoundError):
                name = os.path.basename(exc.filename or "")
                if os.path.abspath(exc.filename or "") == os.path.abspath(self.tariff_csv_path):
                    self.load_error = "missing tariff schedule"
                else:
                    self.load_error = f"missing artifact file: {name}" if name in (*ARTIFACT_FILES, MANIFEST_NAME) else "missing artifact file"
            elif isinstance(exc, ValueError) and "tariff" in str(exc).lower():
                self.load_error = "invalid or untrusted tariff schedule"
            elif isinstance(exc, ValueError) and str(exc).startswith((
                "Untrusted artifacts:", "Untrusted artifact manifest:", "Incompatible artifact manifest",
                "Incompatible artifact model", "Missing or incompatible exploratory artifact provenance",
                "Incompatible artifact provenance fields", "Invalid or sensitive artifact provenance",
                "Invalid artifact dataset digest",
                "Incomplete artifact manifest", "Invalid artifact digest:", "Corrupted artifact:",
                "Incompatible artifact preprocessing policy", "Incompatible inference feature schema",
                "Invalid inference KNN configuration", "Invalid inference feature weights",
                "Missing partition density mapping", "Incompatible manifest query or partition policy",
                "Invalid partition policy", "Incompatible fitted text dimensions",
                "Incompatible inference KD-Tree artifact",
            )):
                self.load_error = str(exc)
            else:
                self.load_error = "invalid or corrupted artifact set"

    def _partition(self, selected_industry: str) -> str:
        normalized = selected_industry.strip().lower()
        return normalized if normalized in SUPPORTED_INDUSTRY_PARTITIONS else map_industry_partition(selected_industry)

    def predict(self, query: PricingQueryDTO) -> PredictionResultDTO:
        """Transform one request, estimate peers, then return corridor/fee KES/hour.

        Uses frozen text/scaler and trained partition density, not request-time
        fitting. Authentication and mentor-country authorization belong to the
        gateway; direct library callers must establish those separately.
        """
        if not self.models_loaded:
            raise RuntimeError(self.load_error or "Inference artifacts are not loaded.")
        assert self.reducer is not None and self.metadata_normalizer is not None
        assert self.spatial_indexer is not None and self.tariff_evaluator is not None and self.inference_config is not None
        config = self.inference_config
        partition = self._partition(query.selected_industry)
        if partition not in config["partition_density"]:
            raise ValueError(f"No trained density for partition '{partition}'.")
        text_vector = ensure_text_dimensions(self.reducer.transform([query.raw_description]))
        raw_metadata = self.metadata_normalizer.build_live_metadata_vector(
            query.mentor_country, query.client_country, query.market_saturation_score, config["partition_density"][partition],
            mentor_cost_of_living_index=query.cost_of_living_index,
        )
        normalized_metadata = self.metadata_normalizer.transform_live_metadata(
            query.mentor_country, query.client_country, query.market_saturation_score, config["partition_density"][partition],
            mentor_cost_of_living_index=query.cost_of_living_index,
        )
        fused = fuse_coordinates(text_vector * config["text_weight"], normalized_metadata * config["metadata_weight"])
        prediction = self.spatial_indexer.predict_base_rate(
            fused, requested_partition=partition, k=config["k_neighbors"],
            allow_fallback=config["allow_fallback"], epsilon=config["idw_epsilon"]
        )
        base_rate = float(prediction["base_predicted_rate"])
        peer_stddev = float(prediction.get("peer_stddev", 0.0))
        bilateral_factor = float(raw_metadata[0, 0])
        corridor = synthesize_corridor(
            base_rate=base_rate,
            peer_stddev=peer_stddev,
            bilateral_factor=bilateral_factor,
            base_rate_floor=query.base_rate_floor,
        )
        quote = self.tariff_evaluator.evaluate_quote(base_rate, query.mentor_country)
        top_terms = self.reducer.top_query_terms(query.raw_description, limit=5) if hasattr(self.reducer, "top_query_terms") else []
        floor_bound_active = query.base_rate_floor is not None and query.base_rate_floor >= (base_rate - 0.75 * peer_stddev)
        floor_exceeds_base = query.base_rate_floor is not None and query.base_rate_floor > base_rate
        return PredictionResultDTO(
            base_predicted_rate=quote["base_predicted_rate"],
            mpesa_tariff_surcharge=quote["mpesa_tariff_surcharge"],
            final_quoted_rate=quote["final_quoted_rate"],
            **corridor,
            currency="KES",
            bilateral_arbitrage_factor=bilateral_factor,
            mentor_country_iso2=quote["mentor_country_iso2"],
            nearest_neighbors=prediction["nearest_neighbors"],
            requested_partition=str(prediction.get("requested_partition") or partition),
            routed_partition=str(prediction.get("routed_partition") or partition),
            fallback_triggered=bool(prediction.get("fallback_triggered", False)),
            peer_rate_stddev=round(peer_stddev, 2),
            base_rate_floor_requested=query.base_rate_floor,
            floor_bound_active=floor_bound_active,
            floor_exceeds_base=floor_exceeds_base,
            top_matched_terms=top_terms,
        )


def _admin_guard(
    dependencies: ServiceDependencies,
    admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token"),
) -> ServiceDependencies:
    configured = dependencies.admin_token
    if not configured:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="administrator authorization required")
    if not admin_token or not hmac.compare_digest(admin_token, configured):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="administrator authorization required")
    return dependencies


def create_app(
    artifact_dir: str = "artifacts",
    macro_lookup_path: str = DEFAULT_MACRO_LOOKUP,
    tariff_csv_path: str = DEFAULT_MPESA_TARIFF_CSV,
    firestore_enabled: bool = False,
    *,
    repository: Optional[Repository] = None,
    mlops: Optional[MLOpsService] = None,
    metrics: Optional[MetricsRegistry] = None,
    inference: Optional[InferenceCallable] = None,
    admin_token: Optional[str] = None,
    token_verifier: Optional[Callable[[str], Dict[str, Any]]] = None,
    readiness_probe: Optional[Callable[[], bool]] = None,
    trusted_manifest_sha256: Optional[str] = None,
    trusted_tariff_sha256: Optional[str] = None,
    cors_allowed_origins: tuple[str, ...] = (),
    seed_platform_mentors: bool = False,
) -> FastAPI:
    """Build a local app or a gateway by injecting its external dependencies.

    With no ``token_verifier`` (the default), pricing is unauthenticated and is
    intended only for local use. Supplying one requires a verified UID and checks
    mentor ownership against ``repository`` before inference. Deployed callers
    should provide a Firestore repository, Firebase token verifier, repository
    ``readiness_probe``, and ``trusted_manifest_sha256`` pinned outside the bundle
    (or configure ``PRICING_ARTIFACT_MANIFEST_SHA256``). The probe gates ``/ready``;
    the pricing path separately requires the Firestore health state and loaded
    runtime artifacts. ``inference`` may replace runtime inference for tests or
    other explicitly injected callers.
    """
    runtime = InferenceRuntime(artifact_dir, macro_lookup_path, tariff_csv_path, firestore_enabled,
                               trusted_manifest_sha256 or os.getenv("PRICING_ARTIFACT_MANIFEST_SHA256"),
                               trusted_tariff_sha256)
    runtime_inference = inference is None
    resolved_inference: InferenceCallable = inference if inference is not None else runtime.predict
    resolved_metrics = metrics or MetricsRegistry()
    dependencies = ServiceDependencies(
        repository=repository or InMemoryRepository(),
        mlops=mlops or MLOpsService(),
        metrics=resolved_metrics,
        inference=resolved_inference,
        admin_token=admin_token if admin_token is not None else os.getenv("MLOPS_ADMIN_TOKEN"),
    )
    if seed_platform_mentors or os.getenv("SEED_PLATFORM_MENTORS", "").strip().lower() in {"1", "true", "yes"}:
        try:
            from src.data.seed_platform_mentors import seed_platform_mentor_profiles
            seed_platform_mentor_profiles(dependencies.repository, include_vocational=True)
        except Exception as exc:
            logger.warning("Auto-seeding platform mentor profiles failed: %s", exc)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if runtime_inference:
            runtime.load()
        app.state.inference_runtime = runtime
        yield

    app = FastAPI(title="Price Optimization Model API", version="1.0.0", lifespan=lifespan)
    app.state.dependencies = dependencies
    if cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cors_allowed_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
            max_age=300,
        )
    # Career Mentor OS platform contract (#99). Closed unless PLATFORM_PRICE_KEY is set.
    register_platform_price(app, dependencies)

    def require_admin(
        admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token"),
    ) -> ServiceDependencies:
        return _admin_guard(dependencies, admin_token)

    @app.middleware("http")
    async def record_api_latency(request: Request, call_next: Any) -> JSONResponse:
        operation = f"api.{request.method.lower()}.{request.url.path}"
        with resolved_metrics.timer(operation):
            response = await call_next(request)
        return response

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": "internal server error"})

    def current_health() -> HealthResponseDTO:
        try:
            database = runtime.database_status if runtime_inference and repository is None else dependencies.repository.health()
        except Exception:
            database = "unavailable"
        models_loaded = runtime.models_loaded if runtime_inference else dependencies.inference is not None
        healthy = models_loaded and database in {"firestore", "memory", "unconfigured"}
        if token_verifier is not None:
            healthy = healthy and database == "firestore"
        return HealthResponseDTO(
            status="HEALTHY" if healthy else "DEGRADED",
            models_loaded=models_loaded,
            database=database if database in {"firestore", "memory", "unconfigured"} else "unavailable",
            artifact_version=(f"v{runtime.manifest['schema_version']}:{runtime.trusted_manifest_sha256[:12]}"
                              if models_loaded and runtime_inference else None),
            dataset_version=runtime.manifest["provenance"]["dataset_version"] if models_loaded and runtime_inference else None,
            source_type=runtime.manifest["provenance"]["source_type"] if models_loaded and runtime_inference else None,
            validation_status=runtime.manifest["provenance"]["validation_status"] if models_loaded and runtime_inference else None,
            readiness_reason=runtime.load_error if runtime_inference and not models_loaded else None,
        )

    @app.get("/health", response_model=HealthStatusDTO)
    async def health() -> HealthStatusDTO:
        state = current_health()
        return HealthStatusDTO.model_validate({**state.model_dump(), "modelsLoaded": state.models_loaded})

    @app.get("/ready", response_model=HealthResponseDTO)
    async def ready() -> Any:
        health_state = current_health()
        if health_state.status == "HEALTHY" and readiness_probe is not None:
            try:
                if not readiness_probe():
                    raise RuntimeError("repository unavailable")
            except Exception:
                health_state = health_state.model_copy(update={"status": "DEGRADED", "database": "unavailable",
                                                        "readiness_reason": "repository unavailable"})
        if health_state.status != "HEALTHY":
            return JSONResponse(status_code=503, content=health_state.model_dump())
        return health_state

    def require_pricing_token(authorization: Optional[str] = Header(default=None)) -> Optional[str]:
        """Verify a bearer token when configured; ``None`` deliberately means local mode."""
        if token_verifier is None:
            return None
        bearer = re.fullmatch(r"Bearer ([^\s]+)", authorization or "", flags=re.IGNORECASE)
        if bearer is None:
            raise HTTPException(status_code=401, detail="valid bearer token required")
        try:
            claims = token_verifier(bearer.group(1))
            uid = claims.get("uid") if isinstance(claims, dict) else None
            if not isinstance(uid, str) or not uid or uid != uid.strip():
                raise ValueError("missing verified UID")
        except Exception as exc:
            raise HTTPException(status_code=401, detail="valid bearer token required") from exc
        if current_health().database != "firestore":
            raise HTTPException(status_code=503, detail="pricing repository unavailable")
        return uid

    @app.get("/api/v1/metadata", response_model=MetadataResponseDTO)
    async def metadata() -> MetadataResponseDTO:
        state = current_health()
        return MetadataResponseDTO(
            industries=list(SUPPORTED_INDUSTRY_PARTITIONS),
            modelsLoaded=state.models_loaded,
        )

    @app.get("/api/v1/me", response_model=SelfProfileDTO)
    async def get_my_profile(uid: Optional[str] = Depends(require_pricing_token)) -> SelfProfileDTO:
        if uid is None:
            raise HTTPException(status_code=401, detail="authentication required")
        try:
            mentor = dependencies.repository.get_mentor_by_auth_uid(uid)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc
        if mentor is None:
            raise HTTPException(status_code=404, detail="mentor profile not found")
        return SelfProfileDTO(
            profileId=mentor["profile_id"],
            fullName=mentor["full_name"],
            email=mentor["email"],
            countryCode=mentor["country_code"],
            accountStatus=mentor.get("account_status", "active"),
            rawText=mentor.get("raw_description"),
        )

    @app.put("/api/v1/me", response_model=SelfProfileDTO)
    async def upsert_my_profile(
        payload: SelfProfileUpsertDTO,
        uid: Optional[str] = Depends(require_pricing_token),
    ) -> SelfProfileDTO:
        if uid is None:
            raise HTTPException(status_code=401, detail="authentication required")
        try:
            existing = dependencies.repository.get_mentor_by_auth_uid(uid)
            profile_id = existing["profile_id"] if existing is not None else f"mentor-{uid}"
            profile_doc = {
                "profile_id": profile_id,
                "auth_uid": uid,
                "full_name": payload.full_name,
                "email": payload.email,
                "country_code": payload.country_code,
                "account_status": (existing or {}).get("account_status", "active"),
            }
            if payload.raw_description is not None:
                profile_doc["raw_description"] = payload.raw_description
            stored = dependencies.repository.upsert_profile(profile_id, profile_doc)
        except (RepositoryError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc
        return SelfProfileDTO(
            profileId=stored["profile_id"],
            fullName=stored["full_name"],
            email=stored["email"],
            countryCode=stored["country_code"],
            accountStatus=stored.get("account_status", "active"),
            rawText=stored.get("raw_description"),
        )

    @app.get("/api/v1/me/history")
    async def get_my_history(
        limit: int = 50,
        uid: Optional[str] = Depends(require_pricing_token),
    ) -> Any:
        if uid is None:
            raise HTTPException(status_code=401, detail="authentication required")
        try:
            with resolved_metrics.timer("database.list_my_transactions"):
                return dependencies.repository.list_transactions_for_uid(uid, limit=limit)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc

    @app.get("/api/v1/me/listings", response_model=List[SelfListingDTO])
    async def get_my_listings(uid: Optional[str] = Depends(require_pricing_token)) -> List[SelfListingDTO]:
        if uid is None:
            raise HTTPException(status_code=401, detail="authentication required")
        try:
            mentor = dependencies.repository.get_mentor_by_auth_uid(uid)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc
        if mentor is None:
            raise HTTPException(status_code=404, detail="mentor profile not found")
        listings = dependencies.repository.list_listings_for_mentor(mentor["profile_id"])
        return [
            SelfListingDTO(
                listingId=item["listing_id"],
                mentorId=item["mentor_id"],
                industryId=item["industry_id"],
                title=item["title"],
                rawText=item["raw_description"],
                verifiedRate=item["verified_rate"],
                isActive=item.get("is_active", True),
                marketCompetitiveness=item.get("market_competitiveness"),
                baseRateFloor=item.get("base_rate_floor"),
            )
            for item in listings
        ]

    @app.put("/api/v1/me/listings/{listing_id}", response_model=SelfListingDTO)
    async def upsert_my_listing(
        listing_id: str,
        payload: SelfListingUpsertDTO,
        uid: Optional[str] = Depends(require_pricing_token),
    ) -> SelfListingDTO:
        if uid is None:
            raise HTTPException(status_code=401, detail="authentication required")
        try:
            mentor = dependencies.repository.get_mentor_by_auth_uid(uid)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc
        if mentor is None:
            raise HTTPException(status_code=404, detail="mentor profile not found")
        if runtime_inference and runtime.models_loaded and runtime.reducer is not None:
            vector = [float(x) for x in ensure_text_dimensions(runtime.reducer.transform([payload.raw_description]))[0]]
        else:
            vector = [0.0] * 50
        listing_doc = {
            "listing_id": listing_id,
            "mentor_id": mentor["profile_id"],
            "industry_id": payload.industry_id,
            "title": payload.title,
            "raw_description": payload.raw_description,
            "latent_svd_vector": vector,
            "verified_rate": payload.verified_rate,
            "is_active": payload.is_active,
            "market_competitiveness": payload.market_competitiveness,
            "base_rate_floor": payload.base_rate_floor,
        }
        try:
            stored = dependencies.repository.upsert_listing(listing_id, listing_doc)
        except (RepositoryError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc
        return SelfListingDTO(
            listingId=stored["listing_id"],
            mentorId=stored["mentor_id"],
            industryId=stored["industry_id"],
            title=stored["title"],
            rawText=stored["raw_description"],
            verifiedRate=stored["verified_rate"],
            isActive=stored.get("is_active", True),
            marketCompetitiveness=stored.get("market_competitiveness"),
            baseRateFloor=stored.get("base_rate_floor"),
        )

    @app.post("/api/v1/quotes/{transaction_id}/feedback", response_model=QuoteFeedbackDTO)
    async def submit_quote_feedback(
        transaction_id: str,
        payload: QuoteFeedbackRequestDTO,
        uid: Optional[str] = Depends(require_pricing_token),
    ) -> QuoteFeedbackDTO:
        if uid is None:
            raise HTTPException(status_code=401, detail="authentication required")
        try:
            tx = dependencies.repository.get_transaction(transaction_id)
        except RepositoryError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc
        if tx is None:
            raise HTTPException(status_code=404, detail="quote transaction not found")
        if tx.get("auth_uid") != uid:
            raise HTTPException(status_code=403, detail="transaction authorization required")
        submitted_at = datetime.now(timezone.utc)
        feedback_doc = {
            "feedback_id": f"fb-{uuid4().hex}",
            "transaction_id": transaction_id,
            "mentor_id": tx.get("mentor_id"),
            "auth_uid": uid,
            "outcome": payload.outcome,
            "actual_rate": payload.actual_rate,
            "notes": payload.notes,
            "submitted_at": submitted_at.isoformat(),
        }
        try:
            stored = dependencies.repository.append_feedback(feedback_doc)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc
        return QuoteFeedbackDTO(
            feedbackId=stored["feedback_id"],
            transactionId=stored["transaction_id"],
            mentorId=stored.get("mentor_id"),
            outcome=stored["outcome"],
            actualRate=stored.get("actual_rate"),
            notes=stored.get("notes"),
            submittedAt=submitted_at,
        )

    @app.post(
        "/api/v1/optimize-price", response_model=CanonicalPredictionResultDTO | PredictionResultDTO,
        description="CamelCase canonical request/response in KES/hour. The snake_case PricingQueryDTO/PredictionResultDTO "
                    "remains supported but is deprecated; do not mix naming styles. "
                    "rawText is required until verified profile hydration (#84) is available.",
    )
    async def optimize_price(query: CanonicalPricingQueryDTO | PricingQueryDTO, background_tasks: BackgroundTasks,
                             response: Response, uid: Optional[str] = Depends(require_pricing_token),
                             ) -> CanonicalPredictionResultDTO | PredictionResultDTO:
        # Protected flow order: verify bearer UID and Firestore availability in
        # the dependency; authorize its active mentor and country; require loaded
        # artifacts; convert/infer/validate the quote; then queue its audit.
        # Failures are 401 (token), 403 (mentor), 422 (request/country/floor),
        # 503 (repository/artifacts/tariff or canonical result), or 500 (unexpected
        # inference failure).
        canonical = isinstance(query, CanonicalPricingQueryDTO)
        if not canonical:
            response.headers["Deprecation"] = "true"
        selected_listing_id: Optional[str] = None
        # A body mentorId is never an authentication credential. The verified
        # Firebase UID must own the stored mentor, even when its IDs differ.
        if uid is not None:
            if query.mentor_id is None:
                raise HTTPException(status_code=403, detail="mentor authorization required")
            try:
                mentor = dependencies.repository.get_mentor(query.mentor_id, uid)
            except RepositoryError as exc:
                raise HTTPException(status_code=403, detail="mentor authorization required") from exc
            except Exception as exc:
                raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc
            if mentor is None or mentor.get("account_status") != "active":
                raise HTTPException(status_code=403, detail="mentor authorization required")

            # 1. Resolve and validate mentor country
            if query.mentor_country is not None:
                if query.mentor_country != mentor.get("country_code"):
                    raise HTTPException(status_code=422, detail="mentorCountry must match verified mentor country")
                resolved_mentor_country = query.mentor_country
            else:
                stored_country = mentor.get("country_code")
                if not isinstance(stored_country, str) or re.fullmatch(r"[A-Za-z]{2}", stored_country) is None:
                    raise HTTPException(status_code=422, detail="missing or invalid verified mentor country code")
                resolved_mentor_country = stored_country.upper()

            # 2. Resolve and validate cost of living override
            if query.cost_of_living_index is not None:
                resolved_cost_of_living = query.cost_of_living_index
            else:
                stored_col = mentor.get("cost_of_living_index")
                if stored_col is not None:
                    if (not isinstance(stored_col, (int, float))
                            or not math.isfinite(stored_col)
                            or not (0.01 <= float(stored_col) <= 1000.0)):
                        raise HTTPException(status_code=422, detail="invalid cost_of_living_index on mentor profile")
                    resolved_cost_of_living = float(stored_col)
                else:
                    resolved_cost_of_living = None

            # 3. Resolve description, listing and industry
            req_listing_id = getattr(query, "listing_id", None)
            req_industry = query.industry if canonical else query.selected_industry
            req_raw_text = query.raw_text if canonical else query.raw_description

            resolved_raw_text: Optional[str] = req_raw_text
            resolved_industry: Optional[str] = req_industry
            resolved_competitiveness: float = query.competitiveness_score
            resolved_floor: Optional[float] = query.base_rate_floor

            if req_listing_id is not None:
                try:
                    listing = dependencies.repository.get_listing(req_listing_id)
                except (RepositoryError, ValidationError) as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                except Exception as exc:
                    raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc
                if listing is None:
                    raise HTTPException(status_code=422, detail=f"listing '{req_listing_id}' not found")
                if listing.get("mentor_id") != query.mentor_id:
                    raise HTTPException(status_code=403, detail="listing does not belong to authorized mentor")
                if not listing.get("is_active", True):
                    raise HTTPException(status_code=422, detail="listing is inactive")
                listing_ind = listing.get("industry_id")
                if resolved_industry is not None:
                    if (listing_ind != resolved_industry
                            and map_industry_partition(listing_ind) != map_industry_partition(resolved_industry)):
                        raise HTTPException(status_code=422, detail="listing industry does not match requested industry")
                else:
                    resolved_industry = listing_ind

                if resolved_raw_text is None:
                    listing_text = listing.get("raw_description")
                    if not isinstance(listing_text, str) or not (20 <= len(listing_text) <= 2000):
                        raise HTTPException(status_code=422, detail="hydrated rawText from listing must be between 20 and 2000 characters")
                    resolved_raw_text = listing_text
                selected_listing_id = req_listing_id

                if ("competitiveness_score" not in query.model_fields_set and "competitivenessScore" not in query.model_fields_set
                        and listing.get("market_competitiveness") is not None):
                    resolved_competitiveness = float(listing["market_competitiveness"])
                if ("base_rate_floor" not in query.model_fields_set and "baseRateFloor" not in query.model_fields_set
                        and listing.get("base_rate_floor") is not None):
                    resolved_floor = float(listing["base_rate_floor"])
            elif resolved_raw_text is None or resolved_industry is None:
                try:
                    listings = dependencies.repository.list_listings_for_mentor(query.mentor_id)
                except (RepositoryError, ValidationError) as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                except Exception as exc:
                    raise HTTPException(status_code=503, detail="pricing repository unavailable") from exc

                active_listings = [l for l in listings if l.get("is_active") is True]
                if resolved_industry is not None:
                    matching = [l for l in active_listings
                                if l.get("industry_id") == resolved_industry
                                or map_industry_partition(l.get("industry_id")) == map_industry_partition(resolved_industry)]
                else:
                    matching = active_listings

                if matching:
                    # Deterministic selection: sort by listing_id ascending
                    selected = sorted(matching, key=lambda l: str(l.get("listing_id")))[0]
                    selected_listing_id = selected.get("listing_id")
                    if resolved_industry is None:
                        resolved_industry = selected.get("industry_id")
                    if resolved_raw_text is None:
                        listing_text = selected.get("raw_description")
                        if not isinstance(listing_text, str) or not (20 <= len(listing_text) <= 2000):
                            raise HTTPException(status_code=422, detail="hydrated rawText from listing must be between 20 and 2000 characters")
                        resolved_raw_text = listing_text
                    if ("competitiveness_score" not in query.model_fields_set and "competitivenessScore" not in query.model_fields_set
                            and selected.get("market_competitiveness") is not None):
                        resolved_competitiveness = float(selected["market_competitiveness"])
                    if ("base_rate_floor" not in query.model_fields_set and "baseRateFloor" not in query.model_fields_set
                            and selected.get("base_rate_floor") is not None):
                        resolved_floor = float(selected["base_rate_floor"])
                elif resolved_raw_text is None:
                    mentor_text = mentor.get("raw_description") or mentor.get("raw_text")
                    if isinstance(mentor_text, str) and (20 <= len(mentor_text) <= 2000):
                        resolved_raw_text = mentor_text
                    elif mentor_text is not None:
                        raise HTTPException(status_code=422, detail="hydrated rawText from mentor profile must be between 20 and 2000 characters")
                    else:
                        raise HTTPException(status_code=422, detail="rawText is required and could not be hydrated from mentor profile or active listings")

            if resolved_industry is None:
                raise HTTPException(status_code=422, detail="industry is required and could not be hydrated")
            if resolved_raw_text is None:
                raise HTTPException(status_code=422, detail="rawText is required and could not be hydrated")

            if not (20 <= len(resolved_raw_text) <= 2000):
                raise HTTPException(status_code=422, detail="rawText must be between 20 and 2000 characters")

            inference_query = PricingQueryDTO(
                mentor_id=query.mentor_id,
                listing_id=selected_listing_id,
                raw_description=resolved_raw_text,
                selected_industry=resolved_industry,
                mentor_country=resolved_mentor_country,
                client_country=query.client_country,
                competitiveness_score=resolved_competitiveness,
                market_saturation_score=resolved_competitiveness,
                base_rate_floor=resolved_floor,
                cost_of_living_index=resolved_cost_of_living,
            )
        else:
            if isinstance(query, CanonicalPricingQueryDTO):
                try:
                    inference_query = query.to_inference_query()
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
            else:
                if query.raw_description is None:
                    raise HTTPException(status_code=422, detail="raw_description is required")
                if query.selected_industry is None:
                    raise HTTPException(status_code=422, detail="selected_industry is required")
                if query.mentor_country is None:
                    raise HTTPException(status_code=422, detail="mentor_country is required")
                inference_query = cast(PricingQueryDTO, query)
        if runtime_inference and not runtime.models_loaded:
            raise HTTPException(status_code=503, detail=runtime.load_error or "model artifacts are not loaded")
        try:
            with resolved_metrics.timer("inference.optimize_price"):
                payload = dependencies.inference(cast(PricingQueryDTO, inference_query))
            prediction = PredictionResultDTO.model_validate(payload)
            if canonical:
                try:
                    result = CanonicalPredictionResultDTO.from_legacy(prediction)
                except ValueError as exc:
                    raise HTTPException(status_code=503, detail="canonical pricing result unavailable") from exc
            else:
                result = prediction
            executed_at = datetime.now(timezone.utc).isoformat()
            audit_payload: Dict[str, Any] = {
                "transaction_id": f"api-{uuid4().hex}",
                "schema_version": 1,
                "selected_industry": inference_query.selected_industry,
                "mentor_country_code": inference_query.mentor_country,
                "client_country_code": inference_query.client_country,
                "base_predicted_rate": prediction.base_predicted_rate,
                "mpesa_tariff_surcharge": prediction.mpesa_tariff_surcharge,
                "final_quoted_rate": prediction.final_quoted_rate,
                "executed_at": executed_at,
            }
            if selected_listing_id is not None:
                audit_payload["listing_id"] = selected_listing_id
            if runtime_inference and runtime.tariff_evaluator is not None:
                audit_payload["tariff_schedule_sha256"] = runtime.tariff_evaluator.schedule_sha256
            if uid is not None:
                audit_payload["mentor_id"] = query.mentor_id
                audit_payload["auth_uid"] = uid
            # The audit is create-only and runs after the response is formed; an
            # audit persistence failure is logged, not converted into a quote error.
            background_tasks.add_task(_append_pricing_audit, dependencies.repository, resolved_metrics, audit_payload)
            return result
        except FloorExceedsCeilingError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except TariffUnavailableError as exc:
            raise HTTPException(status_code=503, detail="M-Pesa tariff unavailable for predicted rate") from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=500, detail="inference failed") from exc

    @app.get("/api/v1/admin/metrics", response_model=MetricsResponseDTO)
    async def admin_metrics(_: ServiceDependencies = Depends(require_admin)) -> MetricsResponseDTO:
        return MetricsResponseDTO(metrics=resolved_metrics.snapshot(), tuning=GridSearchConfigDTO.model_validate(dependencies.mlops.get_tuning().to_dict()))

    @app.get("/api/v1/admin/grid-search", response_model=GridSearchConfigDTO)
    async def get_grid_search(_: ServiceDependencies = Depends(require_admin)) -> GridSearchConfigDTO:
        return GridSearchConfigDTO.model_validate(dependencies.mlops.get_tuning().to_dict())

    @app.put("/api/v1/admin/grid-search", response_model=GridSearchConfigDTO)
    async def update_grid_search(config: GridSearchConfigDTO, _: ServiceDependencies = Depends(require_admin)) -> GridSearchConfigDTO:
        return GridSearchConfigDTO.model_validate(dependencies.mlops.update_tuning(config).to_dict())

    @app.post("/api/v1/admin/retrain", response_model=RetrainResponseDTO)
    async def retrain(_: ServiceDependencies = Depends(require_admin)) -> RetrainResponseDTO:
        result = dependencies.mlops.trigger_retrain()
        return RetrainResponseDTO.model_validate(result)

    @app.get("/api/v1/admin/retrain/{job_id}")
    async def retrain_status(job_id: str, _: ServiceDependencies = Depends(require_admin)) -> Dict[str, Any]:
        return dependencies.mlops.job_status(job_id)

    @app.get("/api/v1/admin/profiles")
    async def list_profiles(limit: int = 500, _: ServiceDependencies = Depends(require_admin)) -> Any:
        with resolved_metrics.timer("database.list_profiles"):
            return dependencies.repository.list_profiles(limit=limit)

    @app.put("/api/v1/admin/profiles/{profile_id}", response_model=ProfileDTO)
    async def upsert_profile(profile_id: str, profile: ProfileDTO, _: ServiceDependencies = Depends(require_admin)) -> ProfileDTO:
        if profile.profile_id != profile_id:
            raise HTTPException(status_code=422, detail="profile_id path and payload must match")
        with resolved_metrics.timer("database.upsert_profile"):
            stored = dependencies.repository.upsert_profile(profile_id, profile.model_dump())
        return ProfileDTO.model_validate(stored)

    @app.delete("/api/v1/admin/profiles/{profile_id}")
    async def delete_profile(profile_id: str, _: ServiceDependencies = Depends(require_admin)) -> Dict[str, Any]:
        try:
            with resolved_metrics.timer("database.delete_profile"):
                deleted = dependencies.repository.delete_profile(profile_id)
        except RepositoryError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"profile_id": profile_id, "deleted": deleted}

    @app.get("/api/v1/admin/history")
    async def list_history(limit: int = 100, _: ServiceDependencies = Depends(require_admin)) -> Any:
        with resolved_metrics.timer("database.list_transactions"):
            return dependencies.repository.list_transactions(limit=limit)

    @app.post("/api/v1/admin/seed-platform-mentors")
    async def seed_platform_mentors_endpoint(
        corpus_path: Optional[str] = None,
        _: ServiceDependencies = Depends(require_admin),
    ) -> Dict[str, Any]:
        with resolved_metrics.timer("database.seed_platform_mentors"):
            from src.data.seed_platform_mentors import seed_platform_mentor_profiles
            return seed_platform_mentor_profiles(dependencies.repository, source=corpus_path)

    @app.get("/api/v1/admin/drift", response_model=DriftSummaryDTO)
    async def admin_drift(
        limit: int = 500,
        _: ServiceDependencies = Depends(require_admin),
    ) -> DriftSummaryDTO:
        transactions = dependencies.repository.list_transactions(limit=limit)
        by_industry: Dict[str, int] = {}
        by_corridor: Dict[str, int] = {}
        rates: List[float] = []
        for tx in transactions:
            ind = str(tx.get("selected_industry") or "unknown")
            by_industry[ind] = by_industry.get(ind, 0) + 1
            mentor_c = str(tx.get("mentor_country_code") or "??")
            client_c = str(tx.get("client_country_code") or "??")
            corridor = f"{mentor_c}->{client_c}"
            by_corridor[corridor] = by_corridor.get(corridor, 0) + 1
            rate = tx.get("final_quoted_rate")
            if isinstance(rate, (int, float)) and math.isfinite(rate):
                rates.append(float(rate))
        avg_rate = round(sum(rates) / len(rates), 2) if rates else None
        return DriftSummaryDTO(
            totalTransactions=len(transactions),
            byIndustry=by_industry,
            byCorridor=by_corridor,
            averageFinalRate=avg_rate,
        )

    @app.get("/api/v1/admin/feedback")
    async def admin_feedback(
        limit: int = 100,
        _: ServiceDependencies = Depends(require_admin),
    ) -> Any:
        with resolved_metrics.timer("database.list_feedback"):
            return dependencies.repository.list_feedback(limit=limit)

    @app.get("/api/v1/admin/artifacts", response_model=ArtifactStatusDTO)
    async def admin_artifacts(_: ServiceDependencies = Depends(require_admin)) -> ArtifactStatusDTO:
        state = current_health()
        return ArtifactStatusDTO(
            modelsLoaded=state.models_loaded,
            artifactVersion=state.artifact_version,
            datasetVersion=state.dataset_version,
            sourceType=state.source_type,
            validationStatus=state.validation_status,
            loadError=state.readiness_reason,
        )

    return app


app = create_app()
