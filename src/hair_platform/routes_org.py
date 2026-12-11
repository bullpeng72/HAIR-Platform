"""조직·직급 체계·배치 API(2026-12-11, `org_structure`) — 관리자와 인사 관리자가 쓴다."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator

from fastapi import Body, Depends, FastAPI, HTTPException

from hair_platform import audit, db, org_structure, personnel_orders
from hair_platform.auth import get_current_user, require_hr, require_people


def _int_or_none(payload: dict, key: str) -> int | None:
    v = payload.get(key)
    if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
        raise HTTPException(status_code=400, detail=f"{key}는 숫자여야 합니다")
    return v


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    @contextlib.contextmanager
    def change(user: sqlite3.Row) -> Iterator[None]:
        """바꾸고, 인사 관리자의 한계를 확인하고, 커밋한다 — 어긋나면 모두 되돌린다."""
        try:
            with db.transaction(conn):  # 연결이 자동 확정이라 rollback()만으로는 되돌려지지 않는다
                before = org_structure.snapshot(conn)
                yield
                org_structure.check_allowed(conn, user, before)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/org-structure")
    def get_org_structure(user: sqlite3.Row = Depends(get_current_user)):
        """조직도(모두) — 부서·사람·소속 에이전트."""
        return org_structure.chart(conn, user["id"])

    @app.get("/api/org-units")
    def list_org_units(user: sqlite3.Row = Depends(require_people)):
        return org_structure.units(conn)

    @app.post("/api/org-units", status_code=201)
    def create_org_unit(payload: dict = Body(...), user: sqlite3.Row = Depends(require_hr)):
        with change(user):
            unit_id = org_structure.create_unit(conn, str(payload.get("name") or ""), _int_or_none(payload, "parent_id"))
            audit.record(conn, user["id"], "org_unit_created", "org_unit", unit_id, after={"name": payload.get("name"), "parent_id": payload.get("parent_id")})
        return {"id": unit_id}

    def order(fn, *args) -> dict:
        try:
            return fn(conn, *args)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/org-units/{unit_id}")
    def update_org_unit(unit_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_hr)):
        """이름·위 부서·부서장 — 보낸 것만 바꾼다(`parent_id`·`head_human_id`는 null이면 비운다). 부서장은 발령으로 남는다."""
        changes: dict = {"parent_id": _int_or_none(payload, "parent_id")} if "parent_id" in payload else {}
        if payload.get("name") is not None:
            changes["name"] = str(payload["name"])
        if not changes and "head_human_id" not in payload:
            raise HTTPException(status_code=400, detail="수정할 값이 없습니다")
        with change(user):
            old = org_structure.get_unit(conn, unit_id)
            if changes:
                org_structure.update_unit(conn, unit_id, changes)
                audit.record(conn, user["id"], "org_unit_updated", "org_unit", unit_id, before={k: old[k] for k in changes}, after=changes)
        done = None
        if "head_human_id" in payload and payload["head_human_id"] != old["head_human_id"]:
            done = order(personnel_orders.create, user, "head", {"unit_id": unit_id, "head_human_id": payload["head_human_id"], "reason": payload.get("reason")})
        return {"id": unit_id, "order": done}

    @app.post("/api/org-units/{unit_id}/close")
    def close_org_unit(unit_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_hr)):
        """부서 폐지 발령 — 사람이나 아래 부서가 있으면 `move_to` 부서로 옮긴다(통합)."""
        return {"id": unit_id, "order": order(personnel_orders.create, user, "close", {"unit_id": unit_id, "move_to": payload.get("move_to"), "reason": payload.get("reason")})}

    @app.get("/api/personnel-orders")
    def list_personnel_orders(user: sqlite3.Row = Depends(require_people)):
        personnel_orders.apply_due(conn)  # 자동화를 끈 서버에서도 화면을 열면 적용된다
        return personnel_orders.listing(conn, user)

    @app.post("/api/personnel-orders", status_code=201)
    def create_personnel_order(payload: dict = Body(...), user: sqlite3.Row = Depends(require_people)):
        return order(personnel_orders.create, user, str(payload.get("kind") or ""), payload)

    @app.post("/api/personnel-orders/{order_id}/decide")
    def decide_personnel_order(order_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_hr)):
        if not isinstance(payload.get("approve"), bool):
            raise HTTPException(status_code=400, detail="approve는 true 또는 false입니다")
        return order(personnel_orders.decide, user, order_id, payload["approve"])

    @app.post("/api/personnel-orders/{order_id}/cancel")
    def cancel_personnel_order(order_id: int, user: sqlite3.Row = Depends(require_people)):
        return order(personnel_orders.cancel, user, order_id)

    @app.post("/api/personnel-orders/{order_id}/reverse")
    def reverse_personnel_order(order_id: int, user: sqlite3.Row = Depends(require_hr)):
        return order(personnel_orders.reverse, user, order_id)

    @app.get("/api/job-levels")
    def list_job_levels(user: sqlite3.Row = Depends(require_people)):
        return org_structure.levels(conn)

    def _level(payload: dict, level_id: int | None, user: sqlite3.Row) -> dict:
        with change(user):
            new_id = org_structure.save_level(conn, str(payload.get("kind") or ""), str(payload.get("name") or ""),
                                              _int_or_none(payload, "rank") or 0, level_id)
            audit.record(conn, user["id"], "job_level_saved", "job_level", new_id, after={k: payload.get(k) for k in ("kind", "name", "rank")})
        return {"id": new_id}

    @app.post("/api/job-levels", status_code=201)
    def create_job_level(payload: dict = Body(...), user: sqlite3.Row = Depends(require_hr)):
        return _level(payload, None, user)

    @app.patch("/api/job-levels/{level_id}")
    def update_job_level(level_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_hr)):
        return _level(payload, level_id, user)

    @app.delete("/api/job-levels/{level_id}")
    def delete_job_level(level_id: int, user: sqlite3.Row = Depends(require_hr)):
        with change(user):
            org_structure.remove_level(conn, level_id)
            audit.record(conn, user["id"], "job_level_deleted", "job_level", level_id)
        return {"id": level_id}

    @app.put("/api/human-pool/{human_id}/placement")
    def put_placement(human_id: int, payload: dict = Body(...), user: sqlite3.Row = Depends(require_hr)):
        """부서·직급·직책·따로 정한 상사 — 보낸 것 중 바뀐 것만 오늘 날짜의 발령으로(null이면 비운다)."""
        old = conn.execute("SELECT * FROM human_pool WHERE id = ?", (human_id,)).fetchone()
        if old is None:
            raise HTTPException(status_code=404, detail="사람을 찾을 수 없습니다")
        changes = {k: _int_or_none(payload, k) for k in personnel_orders.PLACE_KEYS if k in payload}
        changes = {k: v for k, v in changes.items() if v != old[k]}
        if not changes:
            return {"id": human_id, "order": None}
        return {"id": human_id, "order": order(personnel_orders.create, user, "place", {"human_id": human_id, **changes, "reason": payload.get("reason")})}
