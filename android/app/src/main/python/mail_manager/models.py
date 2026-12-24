from dataclasses import dataclass, field
from datetime import datetime


class MailManagerError(Exception):
    """Base class for expected mail manager domain errors."""


@dataclass(frozen=True)
class AccountMetadata:
    id: int
    email: str
    last_refresh_time: datetime | None
    bound: bool
    bound_at: datetime | None
    token_valid: bool
    verification_code: str | None = field(default=None, repr=False)
    verification_code_ciphertext: str | None = field(default=None, repr=False)
    verification_code_received_at: datetime | None = None
    verification_code_sender: str | None = None
    bound_flag: str = ""
    pinned_at: datetime | None = None


@dataclass(frozen=True)
class RevealedCredentials:
    email: str
    password: str = field(repr=False)
    client_id: str = ""
    refresh_token: str = field(default="", repr=False)
    client_secret: str | None = field(default=None, repr=False)
    recovery_email: str | None = None
    bound_flag: str = ""
    pinned_at: datetime | None = None


@dataclass(frozen=True)
class EncryptedAccount:
    email: str
    email_normalized: str
    password_ciphertext: str = field(repr=False)
    client_id: str
    refresh_token_ciphertext: str = field(repr=False)
    client_secret_ciphertext: str | None = field(default=None, repr=False)
    recovery_email: str | None = None
    # None = import did not specify a flag; keep any existing mark.
    bound_flag: str | None = None
    # None = import did not specify pin state; keep existing.
    pinned: bool | None = None
    pinned_at: datetime | None = None


@dataclass(frozen=True)
class EncryptedCredentials:
    email: str
    password_ciphertext: str = field(repr=False)
    client_id: str
    refresh_token_ciphertext: str = field(repr=False)
    client_secret_ciphertext: str | None = field(default=None, repr=False)
    recovery_email: str | None = None
    bound_flag: str = ""
    pinned_at: datetime | None = None


@dataclass(frozen=True)
class MailMessage:
    id: str
    subject: str
    sender: str
    received_at: datetime
    body_preview: str


@dataclass(frozen=True)
class MailView:
    id: str
    subject: str
    sender: str
    date: str
    body_preview: str
    html: str = field(repr=False)


@dataclass(frozen=True)
class AccountSummary:
    id: int
    email: str


@dataclass(frozen=True)
class RefreshClaim:
    client_id: str
    refresh_token_ciphertext: str = field(repr=False)
    email: str = ""
    client_secret_ciphertext: str | None = field(default=None, repr=False)
    password_ciphertext: str | None = field(default=None, repr=False)
    recovery_email: str | None = None
