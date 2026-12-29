"""Thin adapters wrapping existing Bujji modules (zero duplicated click/send paths)."""

from kernel.adapters.existing.code_workspace import CodeWorkspaceAdapter, preview_diff, strip_secrets_from_env
from kernel.adapters.existing.desktop import DesktopActionOutcome, DesktopControlAdapter, TargetHighlight
from kernel.adapters.existing.remote_report import RemoteCallResponse, RemoteReportChannel
from kernel.adapters.existing.whatsapp import WhatsAppKernelAdapter

__all__ = [
    "CodeWorkspaceAdapter",
    "DesktopActionOutcome",
    "DesktopControlAdapter",
    "RemoteCallResponse",
    "RemoteReportChannel",
    "TargetHighlight",
    "WhatsAppKernelAdapter",
    "preview_diff",
    "strip_secrets_from_env",
]
