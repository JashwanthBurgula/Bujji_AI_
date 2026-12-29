"""Thin adapters wrapping existing Bujji modules (zero duplicated click/send paths)."""

from kernel.adapters.existing.whatsapp import WhatsAppKernelAdapter

__all__ = ["WhatsAppKernelAdapter"]
