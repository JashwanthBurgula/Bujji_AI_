"""Google Workspace adapters (K4: Gmail read/draft + Calendar; K6: Docs/Sheets)."""

from kernel.adapters.google.auth import GoogleOAuthConfig, has_valid_google_token
from kernel.adapters.google.calendar import CalendarAdapter
from kernel.adapters.google.docs_sheets import DocsSheetsAdapter
from kernel.adapters.google.gmail import GmailReadDraftAdapter

__all__ = [
    "CalendarAdapter",
    "DocsSheetsAdapter",
    "GmailReadDraftAdapter",
    "GoogleOAuthConfig",
    "has_valid_google_token",
]
