"""Traffic worker runs the per-user traffic limit pass once per tick."""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.services.traffic import worker


@pytest.fixture
def calls(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(worker, "SessionLocal", sessionmaker(bind=engine))
    recorded: list[object] = []

    def fake_reconcile(db):
        recorded.append(db)
        return {"blocked": 0, "unblocked": 0, "reminded": 0}

    monkeypatch.setattr("app.services.user_traffic_limit.reconcile_user_traffic_limits", fake_reconcile)
    return recorded


def _settings(monkeypatch, *, after_sync: bool):
    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: SimpleNamespace(traffic_limit_reconcile_after_sync=after_sync),
    )


@pytest.mark.parametrize(("after_sync", "expected_calls"), [(True, 1), (False, 0)])
def test_collect_user_limit_pass_follows_setting(calls, monkeypatch, after_sync, expected_calls):
    _settings(monkeypatch, after_sync=after_sync)
    worker._collect_all_nodes()
    assert len(calls) == expected_calls


def test_user_limit_failure_does_not_break_collection(monkeypatch):
    def boom(db):
        raise RuntimeError("tg down")

    monkeypatch.setattr("app.services.user_traffic_limit.reconcile_user_traffic_limits", boom)
    rolled_back: list[bool] = []
    worker._reconcile_user_limits(SimpleNamespace(rollback=lambda: rolled_back.append(True)))
    assert rolled_back == [True]


def test_hung_node_gets_short_timeout_and_offline_node_is_skipped(calls, monkeypatch):
    from app.models import Node, NodeStatus
    from app.services import node_adapter

    _settings(monkeypatch, after_sync=False)
    with worker.SessionLocal() as db:
        for name, status in (("up", NodeStatus.online), ("down", NodeStatus.offline)):
            db.add(Node(name=name, host=f"{name}.example", port=9100, status=status))
        db.commit()
    asked: list[tuple[str, float | None]] = []

    def hung(node):
        asked.append((node.name, node_adapter._effective_timeout(node_adapter.HTTP_TIMEOUT).read))
        raise TimeoutError

    monkeypatch.setattr(worker, "get_adapter_for_node", hung)
    worker._collect_all_nodes()
    assert asked == [("up", node_adapter.QUICK_READ_TIMEOUT_SECONDS)]
