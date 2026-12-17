"""Independent ASGI entry point for the Salus V2 modular monolith."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI
from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy.exc import IntegrityError

from app.v2.api.router import router as api_router
from app.v2.api.contracts import ERROR_RESPONSES
from app.v2.api.middleware import (
    invalid_request_id_response,
    normalized_request_id,
    replace_request_id_header,
)
from app.v2.authorization.api import router as authorization_router
from app.v2.authorization.service import AuthorizationService
from app.v2.appointments.api import router as appointments_router
from app.v2.appointments.service import AppointmentService
from app.v2.audit.api import router as audit_router
from app.v2.audit.service import AuditQueryService
from app.v2.clinical.api import router as clinical_router
from app.v2.clinical.care_relationships import CareRelationshipService
from app.v2.clinical.service import ClinicalRecordService, EncounterService
from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.reports.service import ReportService
from app.v2.reports.api import router as reports_router
from app.v2.documents.service import DocumentService
from app.v2.documents.storage import PrivateDocumentStorage
from app.v2.documents.limits import DocumentUploadLimit
from app.v2.notifications.api import router as notifications_router
from app.v2.notifications.outbox import ProductOutbox
from app.v2.notifications.service import NotificationService
from app.v2.identity.api import router as identity_router
from app.v2.identity.alternative_login import AlternativeLoginService
from app.v2.identity.mfa import MfaService
from app.v2.identity.account_api import router as account_router
from app.v2.identity.account_security import AccountSecurityService
from app.v2.identity.mfa_api import router as mfa_router
from app.v2.identity.mfa_crypto import mfa_keys
from app.v2.identity.delivery import (
    IdentityDelivery,
    InMemoryIdentityDelivery,
    LocalFileIdentityDelivery,
    UnavailableIdentityDelivery,
)
from app.v2.identity.errors import IdentityError, PUBLIC_MESSAGES
from app.v2.identity.security import EmailPolicyError, PasswordPolicyError
from app.v2.identity.service import IdentityService
from app.v2.governance.api import router as governance_router
from app.v2.lifecycle.api import router as lifecycle_router
from app.v2.lifecycle.service import LifecycleService
from app.v2.operations.router import router as operations_router
from app.v2.shared.operation_tokens import OperationTokenService, router as operation_tokens_router
from app.v2.observability.api import router as observability_router
from app.v2.observability.logging import configure_structured_logger
from app.v2.observability.metrics import MetricsRegistry
from app.v2.organization.api import router as organization_router
from app.v2.organization.service import OrganizationService
from app.v2.patients.api import router as patients_router
from app.v2.patients.service import PatientService
from app.v2.privacy.api import router as privacy_router
from app.v2.privacy.service import PrivacyService
from app.v2.scheduling.api import router as scheduling_router
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.scheduling.service import SchedulingService
from app.v2.platform.config import (
    AppEnvironment,
    ConfigurationError,
    Settings,
    load_settings,
)
from app.v2.platform.database import create_session_factory, create_v2_engine
from app.v2.platform.safety import require_safe_test_database
from app.v2.shared.clock import Clock, SystemClock
from app.v2.security.http import apply_security_headers, canonical_client_address, is_trusted_peer
from app.v2.security.proxies import Lookup, TrustedProxyResolver


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    return template if isinstance(template, str) else "unmatched"


def create_app(
    settings: Settings | None = None,
    *,
    clock: Clock | None = None,
    identity_delivery: IdentityDelivery | None = None,
    proxy_lookup: Lookup | None = None,
) -> FastAPI:
    validated_settings = settings or load_settings()
    trusted_proxy_networks = validated_settings.trusted_proxy_networks()
    trusted_proxy_hostnames = validated_settings.trusted_proxy_hostnames()
    if validated_settings.app_env is AppEnvironment.TEST:
        require_safe_test_database(validated_settings)
    active_clock = clock or SystemClock()
    if identity_delivery is None:
        if validated_settings.app_env is AppEnvironment.TEST:
            identity_delivery = InMemoryIdentityDelivery()
        elif validated_settings.app_env in {AppEnvironment.DEVELOPMENT, AppEnvironment.DEMO}:
            if validated_settings.identity_delivery_path is None:
                raise ConfigurationError(
                    "IDENTITY_DELIVERY_PATH is required for development/demo"
                )
            identity_delivery = LocalFileIdentityDelivery(
                validated_settings.identity_delivery_path
            )
        else:
            identity_delivery = UnavailableIdentityDelivery()
    engine = create_v2_engine(validated_settings)
    session_factory = create_session_factory(engine)
    operational_logger = configure_structured_logger(
        component="api", environment=validated_settings.app_env.value
    )
    metrics_registry = MetricsRegistry()
    proxy_resolver = TrustedProxyResolver(
        trusted_proxy_networks,
        trusted_proxy_hostnames,
        lookup=proxy_lookup,
        on_failure=lambda: operational_logger.emit(
            logging.WARNING, "trusted_proxy_resolution", result="failed_closed", error_category="dns"
        ),
    )
    untrusted_forwarding_reported = False
    identity_service = IdentityService(
        clock=active_clock,
        delivery=identity_delivery,
        audit_ip_hmac_key=validated_settings.audit_ip_hmac_key_bytes(),
        auth_throttle_hmac_key=validated_settings.auth_throttle_hmac_key_bytes(),
    )
    mfa_service = MfaService(
        clock=active_clock,
        audit=identity_service.audit,
        keys=mfa_keys(validated_settings),
        auth_throttle_hmac_key=validated_settings.auth_throttle_hmac_key_bytes(),
        webauthn=validated_settings.webauthn_relying_party(),
    )
    if not mfa_service.keys.dedicated:
        # ADR-042 D2: outside production_like a derived key is tolerated, but it is reported at every startup.
        operational_logger.emit(logging.WARNING, "mfa_encryption_key", result="derived_fallback_key")
    authorization_service = AuthorizationService(identity_service.audit, active_clock)
    scheduling_locks = SchedulingLockManager()
    organization_service = OrganizationService(
        active_clock, identity_service.audit, scheduling_locks, organization_timezone=validated_settings.organization_timezone
    )
    scheduling_service = SchedulingService(
        active_clock, identity_service.audit, scheduling_locks, organization_timezone=validated_settings.organization_timezone
    )
    care_relationship_service = CareRelationshipService(active_clock, identity_service.audit, validated_settings.organization_timezone)
    product_outbox = ProductOutbox(active_clock)
    appointment_service = AppointmentService(
        active_clock,
        identity_service.audit,
        scheduling_service,
        scheduling_locks,
        care_relationship_service,
        product_outbox,
    )
    encounter_service = EncounterService(
        active_clock,
        identity_service.audit,
        appointment_service,
        care_relationship_service,
    )
    clinical_record_service = ClinicalRecordService(
        active_clock, identity_service.audit, encounter_service, care_relationship_service
    )
    patient_service = PatientService(active_clock, identity_service)
    privacy_service = PrivacyService(active_clock, identity_service.audit)
    lifecycle_service = LifecycleService(active_clock, identity_service.audit, scheduling_locks)
    report_service = ReportService(active_clock, identity_service.audit, ClinicalReportContext(encounter_service, care_relationship_service))
    report_service.outbox = product_outbox
    document_storage = PrivateDocumentStorage(validated_settings.document_storage_root, validated_settings.app_env.value) if validated_settings.document_storage_root else None
    document_service = DocumentService(active_clock, identity_service.audit, report_service, document_storage)
    report_service.document_links = document_service.version_links

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        engine.dispose()

    application = FastAPI(
        title="Poliambulatorio Salus API V2",
        version="2.0.0-core",
        lifespan=lifespan,
        responses=ERROR_RESPONSES,
        # Lotto 4 / L3-BL-23: no automatic slash redirect (its Location was built from the client Host header).
        redirect_slashes=False,
        docs_url=None if validated_settings.app_env is AppEnvironment.PRODUCTION_LIKE else "/docs",
        redoc_url=None if validated_settings.app_env is AppEnvironment.PRODUCTION_LIKE else "/redoc",
        openapi_url=None if validated_settings.app_env is AppEnvironment.PRODUCTION_LIKE else "/openapi.json",
    )
    application.state.settings = validated_settings
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.clock = active_clock
    application.state.identity_delivery = identity_delivery
    application.state.identity_service = identity_service
    application.state.mfa_service = mfa_service
    application.state.alternative_login = AlternativeLoginService(identity=identity_service, mfa=mfa_service)
    application.state.account_security = AccountSecurityService(identity_service, mfa_service)
    application.state.authorization_service = authorization_service
    application.state.organization_service = organization_service
    application.state.scheduling_service = scheduling_service
    application.state.appointment_service = appointment_service
    application.state.care_relationship_service = care_relationship_service
    application.state.encounter_service = encounter_service
    application.state.clinical_record_service = clinical_record_service
    application.state.patient_service = patient_service
    application.state.privacy_service = privacy_service
    application.state.lifecycle_service = lifecycle_service
    application.state.report_service = report_service
    application.state.document_service = document_service
    # C05.2-final ADR-049: server-issued operation tokens (identity of a logical clinical operation, read-only reconciliation).
    application.state.operation_token_service = OperationTokenService(
        active_clock, encounter_service, document_service,
        max_open=validated_settings.operation_tokens_max_open, max_per_hour=validated_settings.operation_tokens_max_per_hour)
    application.state.document_storage = document_storage
    application.state.audit_query_service = AuditQueryService(active_clock, identity_service.audit)
    application.state.notification_service = NotificationService(active_clock)
    application.state.product_outbox = product_outbox
    application.state.operational_logger = operational_logger
    application.state.metrics = metrics_registry
    application.add_middleware(DocumentUploadLimit)

    @application.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        nonlocal untrusted_forwarding_reported
        started = perf_counter()
        peer = request.client.host if request.client else None
        forwarded_for = request.headers.getlist("X-Forwarded-For")
        # Proxy names are resolved only when a forwarded header must be evaluated (not for healthchecks).
        proxy_networks = await proxy_resolver.networks() if forwarded_for else trusted_proxy_networks
        request.state.client_address = canonical_client_address(peer, forwarded_for, proxy_networks)
        if forwarded_for and not untrusted_forwarding_reported and not is_trusted_peer(peer, proxy_networks):
            # Misconfiguration signal (e.g. TRUSTED_PROXIES not matching nginx): reported once, no address logged.
            untrusted_forwarding_reported = True
            operational_logger.emit(
                logging.WARNING, "trusted_proxy_mismatch", result="untrusted_forwarded_header_ignored"
            )
        try:
            request_id = normalized_request_id(request.headers.get("X-Request-ID"))
        except ValueError:
            response = invalid_request_id_response()
            response.headers["X-Request-ID"] = str(uuid4())
            apply_security_headers(response.headers, validated_settings)
            duration = perf_counter() - started
            metrics_registry.observe_http(
                method=request.method, route="unmatched",
                status=response.status_code, duration=duration,
            )
            operational_logger.emit(
                logging.WARNING, "http_request", request_id=response.headers["X-Request-ID"],
                method=request.method, route="unmatched", status=response.status_code,
                duration_ms=round(duration * 1000, 3), result="invalid_request_id",
            )
            return response
        replace_request_id_header(request, request_id)
        try:
            response = await call_next(request)
        except Exception as exc:
            # Lotto 4 / L3-BL-17: answer the generic 500 here instead of re-raising to the ASGI server, which would log
            # the full traceback (SQL text and any value PostgreSQL embeds in its message). Only the exception type is
            # logged; the response carries the request id and the security headers like every other response.
            duration = perf_counter() - started
            route = _route_template(request)
            metrics_registry.observe_http(
                method=request.method, route=route, status=500, duration=duration
            )
            operational_logger.emit(
                logging.ERROR, "http_request", request_id=request_id,
                method=request.method, route=route, status=500,
                duration_ms=round(duration * 1000, 3), result="server_error",
                error_category=type(exc).__name__,
            )
            response = JSONResponse(
                status_code=500,
                content={"code": "INTERNAL_ERROR", "message": "The request could not be completed", "details": {}},
            )
            response.headers["X-Request-ID"] = request_id
            apply_security_headers(response.headers, validated_settings)
            return response
        response.headers["X-Request-ID"] = request_id
        apply_security_headers(response.headers, validated_settings)
        duration = perf_counter() - started
        route = _route_template(request)
        metrics_registry.observe_http(
            method=request.method, route=route,
            status=response.status_code, duration=duration,
        )
        level = logging.ERROR if response.status_code >= 500 else (
            logging.WARNING if response.status_code >= 400 else logging.INFO
        )
        operational_logger.emit(
            level, "http_request", request_id=request_id, method=request.method,
            route=route, status=response.status_code,
            duration_ms=round(duration * 1000, 3),
            result=("server_error" if response.status_code >= 500 else
                    "client_error" if response.status_code >= 400 else "success"),
        )
        return response

    @application.exception_handler(IdentityError)
    async def identity_error_handler(_request: Request, exc: IdentityError):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": exc.code,
                "message": PUBLIC_MESSAGES[exc.code],
                # C06 ADR-049 Rev2: only errors that declare public details (opaque ids, never clinical content) fill this.
                "details": getattr(exc, "public_details", {}),
            },
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, _exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed",
                "details": {},
            },
        )

    @application.exception_handler(StarletteHTTPException)
    async def http_error_handler(_request: Request, exc: StarletteHTTPException):
        code, message = {
            404: ("RESOURCE_NOT_FOUND", "The requested resource was not found"),
            405: ("METHOD_NOT_ALLOWED", "The HTTP method is not allowed for this resource"),
        }.get(exc.status_code, ("INVALID_REQUEST", "The request cannot be processed"))
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": code, "message": message, "details": {}},
        )

    @application.exception_handler(IntegrityError)
    async def integrity_error_handler(_request: Request, _exc: IntegrityError):
        return JSONResponse(
            status_code=409,
            content={
                "code": "RESOURCE_CONFLICT",
                "message": "The resource conflicts with existing data",
                "details": {},
            },
        )

    @application.exception_handler(PasswordPolicyError)
    @application.exception_handler(EmailPolicyError)
    async def identity_validation_error_handler(_request: Request, _exc: ValueError):
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed",
                "details": {},
            },
        )

    @application.exception_handler(Exception)
    async def unexpected_error_handler(_request: Request, _exc: Exception):
        return JSONResponse(
            status_code=500,
            content={
                "code": "INTERNAL_ERROR",
                "message": "The request could not be completed",
                "details": {},
            },
        )
    application.include_router(operations_router)
    application.include_router(observability_router)
    application.include_router(api_router)
    application.include_router(identity_router)
    application.include_router(mfa_router)
    application.include_router(account_router)
    application.include_router(authorization_router)
    application.include_router(patients_router)
    application.include_router(organization_router)
    application.include_router(scheduling_router)
    application.include_router(appointments_router)
    application.include_router(clinical_router)
    application.include_router(operation_tokens_router)
    application.include_router(reports_router)
    application.include_router(audit_router)
    application.include_router(notifications_router)
    application.include_router(privacy_router)
    application.include_router(governance_router)
    application.include_router(lifecycle_router)
    return application


app = create_app()
