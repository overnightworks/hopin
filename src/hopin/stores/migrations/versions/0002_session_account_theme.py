"""The session row holds the person's choice of light or dark, as the issuer gave it at sign-in.

Expand only: a nullable column without a default or a backfill, so a running process that does not know it keeps working
on the wider table.
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.add_column("sessions", sa.Column("account_theme", sa.Text()))
