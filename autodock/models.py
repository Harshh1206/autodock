"""Typed data models shared across AutoDOCK components.

These models are intentionally plain dataclasses so that every stage of the
pipeline (scan -> plan -> generate -> deploy) can be serialized to JSON and
reviewed by a human or an AI agent before the next step runs.
"""

from __future__ import annotations

import dataclasses
import enum
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class Severity(str, enum.Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "informational"


class CheckStatus(str, enum.Enum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    NOT_APPLICABLE = "not_applicable"


class ServiceKind(str, enum.Enum):
    APP = "app"
    DATABASE = "database"
    CACHE = "cache"
    BROKER = "broker"
    PROXY = "proxy"


def _serialize(value: Any) -> Any:
    if isinstance(value, enum.Enum):
        return value.value
    if dataclasses.is_dataclass(value):
        return {k: _serialize(v) for k, v in dataclasses.asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): _serialize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_serialize(v) for v in value]
    return value


def to_dict(value: Any) -> Any:
    """Recursively convert dataclasses/enums into JSON-friendly primitives."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _serialize(getattr(value, f.name)) for f in dataclasses.fields(value)}
    return _serialize(value)


@dataclass
class PortMapping:
    container_port: int
    host_port: Optional[int] = None
    protocol: str = "tcp"
    host_ip: str = "127.0.0.1"

    @property
    def published(self) -> bool:
        return self.host_port is not None

    def compose_value(self) -> str:
        if self.host_port is None:
            return f"{self.container_port}/{self.protocol}"
        host = f"{self.host_ip}:" if self.host_ip else ""
        return f"{host}{self.host_port}:{self.container_port}/{self.protocol}"


@dataclass
class HealthCheckSpec:
    test: List[str]
    interval: str = "30s"
    timeout: str = "5s"
    retries: int = 5
    start_period: str = "20s"
    enabled: bool = True

    def to_compose(self) -> Dict[str, Any]:
        return {
            "test": self.test,
            "interval": self.interval,
            "timeout": self.timeout,
            "retries": self.retries,
            "start_period": self.start_period,
        }


@dataclass
class DetectedService:
    name: str
    kind: ServiceKind = ServiceKind.APP
    language: Optional[str] = None
    framework: Optional[str] = None
    path: str = "."
    entry_point: Optional[str] = None
    port: Optional[int] = None
    dependencies: List[str] = field(default_factory=list)
    confidence: str = "medium"
    evidence: List[str] = field(default_factory=list)
    scripts: Dict[str, str] = field(default_factory=dict)
    env_keys: List[str] = field(default_factory=list)
    build_output: Optional[str] = None


@dataclass
class RepositoryInventory:
    root: str
    project_name: str
    languages: Dict[str, int] = field(default_factory=dict)
    package_managers: List[str] = field(default_factory=list)
    frameworks: List[str] = field(default_factory=list)
    manifests: List[str] = field(default_factory=list)
    entry_points: List[str] = field(default_factory=list)
    dependencies: Dict[str, List[str]] = field(default_factory=dict)
    databases: List[str] = field(default_factory=list)
    caches: List[str] = field(default_factory=list)
    brokers: List[str] = field(default_factory=list)
    services: List[DetectedService] = field(default_factory=list)
    dockerfiles: List[str] = field(default_factory=list)
    compose_files: List[str] = field(default_factory=list)
    env_files: List[str] = field(default_factory=list)
    has_existing_infrastructure: bool = False
    files_scanned: int = 0
    uncertainties: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)


@dataclass
class ServicePlan:
    name: str
    kind: ServiceKind
    responsibility: str
    image: str
    language: Optional[str] = None
    framework: Optional[str] = None
    build_context: Optional[str] = None
    dockerfile: Optional[str] = None
    ports: List[PortMapping] = field(default_factory=list)
    volumes: List[str] = field(default_factory=list)
    environment: Dict[str, str] = field(default_factory=dict)
    healthcheck: Optional[HealthCheckSpec] = None
    depends_on: List[str] = field(default_factory=list)
    command: Optional[str] = None
    restart: str = "unless-stopped"
    user: Optional[str] = None
    networks: List[str] = field(default_factory=list)
    resource_limits: Dict[str, str] = field(default_factory=dict)
    rationale: str = ""
    security_notes: List[str] = field(default_factory=list)
    internal: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)


@dataclass
class ArchitecturePlan:
    project_name: str
    services: List[ServicePlan] = field(default_factory=list)
    networks: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    volumes: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    risks: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    source_inventory: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)

    def service(self, name: str) -> Optional[ServicePlan]:
        for svc in self.services:
            if svc.name == name:
                return svc
        return None


@dataclass
class CheckResult:
    name: str
    layer: str
    status: CheckStatus
    detail: str = ""
    duration_ms: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)


@dataclass
class Finding:
    rule_id: str
    title: str
    severity: Severity
    resource: str
    detail: str
    recommendation: str

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)


@dataclass
class ApprovalRecord:
    action: str
    description: str
    consequences: str
    approved: bool
    decided_by: str = "system"
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return to_dict(self)
