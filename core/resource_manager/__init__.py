from __future__ import annotations

from core.resource_manager.hardware import (
    PERFORMANCE_PROFILES,
    HardwareProfile,
    detect_hardware_profile,
    recommend_for_hardware,
)
from core.resource_manager.manager import (
    RESOURCE_BADGES,
    InventorySnapshot,
    ManagedResource,
    RepairReport,
    ResourceUpdateManager,
    load_app_version,
)

__all__ = [
    "PERFORMANCE_PROFILES",
    "RESOURCE_BADGES",
    "HardwareProfile",
    "InventorySnapshot",
    "ManagedResource",
    "RepairReport",
    "ResourceUpdateManager",
    "detect_hardware_profile",
    "load_app_version",
    "recommend_for_hardware",
]
