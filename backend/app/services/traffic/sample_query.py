"""Building blocks for sums over ``user_traffic_sample`` (hundreds of thousands of rows)."""

from __future__ import annotations

from sqlalchemy.sql import operators
from sqlalchemy.sql.elements import UnaryExpression

from app.models import UserTrafficSample


def created_at_not_indexed() -> UnaryExpression:
    """``+created_at``: hides the column from the (node_id, created_at) index.

    With ``node_id`` fixed SQLite then reads the covering
    ``ix_user_traffic_sample_node_client_created`` instead of every client's rows of the period.
    """
    return UnaryExpression(
        UserTrafficSample.created_at,
        operator=operators.custom_op("+"),
        type_=UserTrafficSample.created_at.type,
    )
