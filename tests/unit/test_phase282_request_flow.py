"""업무 요청 전 과정(2026-12-10, 계정별·상사 유무별 점검) — 권한, 요청한 사람에게 돌려주기, 진행 상태, 결재 한 번, 구성원의 실행."""

from __future__ import annotations

import pytest

from hair_platform import approvals, brief_flow, inbox, job_queue, org_policy, resource_lifecycle, run_limits
from hair_platform import pipeline_runtime as pr
from hair_platform.auth import Role, create_user

PASSWORD = "pass12345"


class World:
    """admin1 ← boss ← mgr ← mem. mgr2·mem2는 상사가 없다."""

    def __init__(self, client, conn):
        self.client, self.conn, self.ids, self.human, self.tokens = client, conn, {}, {}, {}
        for name, role in (("adm", Role.ADMIN), ("boss", Role.MANAGER), ("mgr", Role.MANAGER), ("mgr2", Role.MANAGER),
                           ("mem", Role.MEMBER), ("mem2", Role.MEMBER), ("view", Role.VIEWER)):
            self.ids[name] = create_user(conn, name, PASSWORD, role)
        for who, boss in (("mem", "mgr"), ("mgr", "boss"), ("boss", "adm")):
            conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (self.ids[boss], self.ids[who]))
        for name in ("mem", "mem2", "mgr"):
            self.human[name] = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES (?, '개발', '[]', ?)",
                                            (name, self.ids[name])).lastrowid
        self.template = pr.create_pipeline_template(conn, self.ids["adm"], "보고서 파이프라인")
        pr.add_stage(conn, self.ids["adm"], self.template, "요구", "single", [("기획서 작성자", "")], is_requirements_source=True)
        conn.commit()

    def call(self, who, method, path, body=None):
        if who not in self.tokens:
            self.tokens[who] = self.client.post("/login", json={"username": who, "password": PASSWORD}).json()["token"]
        return self.client.request(method, path, json=body, headers={"Authorization": "Bearer " + self.tokens[who]})

    def ok(self, who, method, path, body=None):
        r = self.call(who, method, path, body)
        assert r.status_code < 300, (r.status_code, r.text)
        return r.json()

    def brief(self, who, text="주간 보고서 초안을 써 줘"):
        return self.ok(who, "POST", "/api/briefs", {"raw_text": text})["id"]

    def task(self, who):
        b = self.brief(who)
        return b, self.ok("adm", "POST", f"/api/briefs/{b}/tasks", {"tasks": [{"role_name": "보고서 작성", "required_skills": []}]})["tasks"][0]["id"]

    def inbox(self, who):
        role = self.conn.execute("SELECT role FROM users WHERE id = ?", (self.ids[who],)).fetchone()[0]
        return inbox.get_inbox(self.conn, self.ids[who], role)

    def types(self, who):
        return [i["type"] for i in self.inbox(who)]

    def line(self, approval_ids):
        return [self.conn.execute("SELECT u.username FROM approvals a LEFT JOIN users u ON u.id = a.approver_id WHERE a.id = ?",
                                  (i,)).fetchone()[0] for i in approval_ids]

    def start(self, who, brief):
        return self.ok(who, "POST", f"/api/briefs/{brief}/start-pipeline", {"pipeline_template_id": self.template})

    def stage(self, run, output="## 요구사항\n- R1\n\n## 확인 필요\n- 대상 부서가 어디인가요?\n"):
        """1단계를 마치고 결재를 기다리는 상태로 만든다 → (단계 기록 id, 결재 id 목록)."""
        stage = self.conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ?", (self.template,)).fetchone()[0]
        actor = self.conn.execute("SELECT actor_id FROM pipeline_runs WHERE id = ?", (run,)).fetchone()[0]
        rs = self.conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) VALUES (?, ?, 1, 'passed', ?)",
                               (run, stage, output)).lastrowid
        ids = approvals.create_approval_chain(self.conn, actor, "pipeline_run_stage", rs)
        self.conn.execute("UPDATE pipeline_runs SET status = 'paused_for_approval' WHERE id = ?", (run,))
        self.conn.commit()
        return rs, ids

    def finish(self, run):
        self.conn.execute("UPDATE pipeline_runs SET status = 'completed', finished_at = datetime('now') WHERE id = ?", (run,))
        self.conn.commit()

    def agent(self):
        return self.conn.execute("SELECT id FROM agent_pool WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()[0]


@pytest.fixture
def w(client_and_conn, monkeypatch):
    monkeypatch.setattr(job_queue, "enqueue", lambda *a, **k: None)  # 실제 실행은 하지 않는다
    yield World(*client_and_conn)
    org_policy._STATE["ai_assignment_approval"] = org_policy.DEFAULT_AI_ASSIGNMENT_MODE


# ---------------------------------------------------------------- 1. 권한

def test_nobody_can_assign_themselves_to_work_they_cannot_see(w):
    _b, t = w.task("adm")
    body = {"resource_type": "human", "resource_id": w.human["mem2"]}
    assert w.call("mem2", "POST", f"/api/tasks/{t}/assignments", body).status_code == 403
    assert w.call("mem2", "POST", f"/api/tasks/{t}/match").status_code == 403
    assert w.call("mem2", "POST", f"/api/tasks/{t}/execute-pipeline", {"pipeline_template_id": w.template}).status_code == 403
    w.conn.execute("INSERT INTO task_participants (task_id, participant_type, participant_id, invited_by) VALUES (?, 'human', ?, ?)",
                   (t, w.ids["mem2"], w.ids["adm"]))
    w.conn.commit()
    assert w.ok("mem2", "POST", f"/api/tasks/{t}/assignments", body)["status"] == "confirmed"  # 초대받았으면 된다


@pytest.mark.parametrize("who, status", [("view", 403), ("mem2", 403), ("mem", 200), ("mgr2", 200), ("adm", 200)])
def test_request_details_are_visible_only_to_people_involved(w, who, status):
    b, t = w.task("mem")
    assert w.call(who, "GET", f"/api/briefs/{b}/tasks").status_code == status
    assert w.call(who, "GET", f"/api/tasks/{t}/assignments").status_code == status


def test_naming_a_subordinate_as_team_leader_does_not_allow_self_approval(w):
    _b, t = w.task("mem")
    team = w.conn.execute("INSERT INTO teams (name, is_active) VALUES ('팀', 1)").lastrowid
    w.conn.commit()
    r = w.ok("mgr", "POST", f"/api/tasks/{t}/assignments", {"resource_type": "team", "resource_id": team, "team_leader_id": w.ids["mem"]})
    assert w.line(r["approval_ids"]) == ["boss"]  # 리더(mem)의 상사는 요청한 mgr 자신이라 그 윗사람
    assert w.call("mgr", "POST", f"/api/approvals/{r['approval_id']}/decide", {"approve": True}).status_code == 403
    assert w.ok("boss", "POST", f"/api/approvals/{r['approval_id']}/decide", {"approve": True})["status"] == "approved"


def test_the_unused_brief_approval_api_is_gone(w):
    b = w.brief("mem")
    assert w.call("mem2", "POST", f"/api/approvals?subject_type=brief&subject_id={b}").status_code == 405


# ---------------------------------------------------------------- 2. 요청한 사람

def test_a_new_request_reaches_the_boss_and_only_the_boss(w):
    b = w.brief("mem", "제안서를 써 줘")
    assert [(i["brief_id"], i["requested_by_username"]) for i in w.inbox("mgr") if i["type"] == "brief_new"] == [(b, "mem")]
    assert all("brief_new" not in w.types(x) for x in ("adm", "boss", "mgr2"))
    w.brief("mem2")  # 상사가 없으면 admin·manager 모두에게
    assert all("brief_new" in w.types(x) for x in ("adm", "boss", "mgr2"))
    w.start("mgr", b)
    assert b not in [i.get("brief_id") for i in w.inbox("mgr") if i["type"] == "brief_new"]


def test_requester_can_edit_and_withdraw_until_it_starts(w):
    b = w.brief("mem")
    assert w.call("mem2", "PATCH", f"/api/briefs/{b}", {"raw_text": "x"}).status_code == 403
    w.ok("mem", "PATCH", f"/api/briefs/{b}", {"raw_text": "고친 내용"})
    assert w.call("mgr", "POST", f"/api/briefs/{b}/withdraw").status_code == 403
    w.ok("mem", "POST", f"/api/briefs/{b}/withdraw")
    assert w.ok("mem", "GET", "/api/briefs")[0]["progress"] == "withdrawn"
    b2, _t = w.task("mem")
    assert w.call("mem", "PATCH", f"/api/briefs/{b2}", {"raw_text": "x"}).status_code == 409
    assert w.call("mem", "POST", "/api/briefs/99999/withdraw").status_code == 404


def test_declining_a_request_tells_the_requester_why(w):
    b = w.brief("mem")
    assert w.call("mem", "POST", f"/api/briefs/{b}/decline", {"reason": "x"}).status_code == 403
    assert w.call("mgr", "POST", f"/api/briefs/{b}/decline", {"reason": " "}).status_code == 409
    w.ok("mgr", "POST", f"/api/briefs/{b}/decline", {"reason": "기한을 적어 주세요"})
    notice = next(i for i in w.inbox("mem") if i["type"] == "returned")
    assert notice["kind"] == "brief" and notice["reason"] == "기한을 적어 주세요" and notice["dismissable"]


def test_requester_answers_the_ai_and_the_run_can_be_stopped(w):
    b = w.brief("mem")
    run = w.start("mgr", b)["run_id"]  # 매니저가 시작해도 요청한 사람의 이름으로 돈다
    _rs, ids = w.stage(run)
    assert w.line(ids) == ["mgr"]
    ask = next(i for i in w.inbox("mem") if i["type"] == "answer_needed")
    assert ask["questions"] == ["대상 부서가 어디인가요?"] and ask["approval_id"] == ids[0]
    body = {"answers": [{"question": ask["questions"][0], "answer": "영업"}]}
    assert w.call("mem2", "POST", f"/api/approvals/{ids[0]}/answers", body).status_code == 403
    w.ok("mem", "POST", f"/api/approvals/{ids[0]}/answers", body)
    assert "answer_needed" not in w.types("mem")
    assert w.ok("mem", "POST", f"/api/pipeline-runs/{run}/cancel")["status"] == "cancelled"
    assert w.conn.execute("SELECT status FROM approvals WHERE id = ?", ids).fetchone()[0] == "skipped"  # 멈춘 실행의 결재는 남지 않는다


def test_requester_hears_back_when_someone_else_runs_the_work(w):
    """매니저가 자기 이름으로 실행해도 요청한 사람이 묻는 말에 답하고 끝난 것을 안다."""
    _b, t = w.task("mem")
    run = w.ok("mgr", "POST", f"/api/tasks/{t}/execute-pipeline", {"pipeline_template_id": w.template})["run_id"]
    _rs, ids = w.stage(run)
    assert {"answer_needed", "pipeline_waiting"} <= set(w.types("mem"))
    w.ok("mem", "POST", f"/api/approvals/{ids[0]}/answers", {"answers": [{"question": "대상 부서가 어디인가요?", "answer": "영업"}]})
    w.finish(run)
    done = [i for i in w.inbox("mem") if i["type"] in ("result_confirm", "pipeline_completed", "completed")]
    assert [(i["type"], i["section"]) for i in done] == [("result_confirm", "act")]  # 확인은 할 일이고, 한 번만 알린다(2026-12-11)


def test_rejections_need_a_reason_and_reach_the_requester(w):
    b = w.brief("mem")
    _rs, ids = w.stage(w.start("mem", b)["run_id"])
    assert w.call("mgr", "POST", f"/api/approvals/{ids[0]}/decide", {"approve": False}).status_code == 400
    w.ok("mgr", "POST", f"/api/approvals/{ids[0]}/decide", {"approve": False, "reason": "범위가 넓습니다"})
    assert next(i for i in w.inbox("mem") if i["type"] == "returned")["reason"] == "범위가 넓습니다"


def test_the_person_given_the_work_can_hand_it_back(w):
    _b, t = w.task("adm")
    a = w.ok("mgr", "POST", f"/api/tasks/{t}/assignments", {"resource_type": "human", "resource_id": w.human["mem"]})["assignment_id"]
    assert next(i for i in w.inbox("mem") if i["type"] == "assigned_to_me")["assignment_id"] == a
    assert w.call("mem2", "POST", f"/api/assignments/{a}/decline", {"reason": "x"}).status_code == 403
    assert w.call("mem", "POST", f"/api/assignments/{a}/decline", {"reason": ""}).status_code == 400
    w.ok("mem", "POST", f"/api/assignments/{a}/decline", {"reason": "휴가입니다"})
    assert next(i for i in w.inbox("mgr") if i["type"] == "returned")["reason"] == "휴가입니다"
    assert "assigned_to_me" not in w.types("mem")


# ---------------------------------------------------------------- 3. 상태

def test_progress_follows_the_work_until_the_requester_confirms(w):
    b = w.brief("mem")

    def progress():
        return next(x["progress"] for x in w.ok("mem", "GET", "/api/briefs") if x["id"] == b)

    assert progress() == "waiting"
    assert w.call("mem", "POST", f"/api/briefs/{b}/confirm").status_code == 409
    started = w.start("mem", b)
    assert progress() == "in_progress"
    assert w.conn.execute("SELECT status FROM tasks WHERE id = ?", (started["task_id"],)).fetchone()[0] == "in_progress"
    w.stage(started["run_id"])
    assert progress() == "approval"
    w.finish(started["run_id"])
    assert progress() == "confirm"
    assert w.call("mem2", "POST", f"/api/briefs/{b}/confirm").status_code == 403
    w.ok("mem", "POST", f"/api/briefs/{b}/confirm")
    assert progress() == "done"
    assert w.conn.execute("SELECT status FROM tasks WHERE id = ?", (started["task_id"],)).fetchone()[0] == "done"


def test_cancelling_a_pipeline_assignment_stops_the_run(w):
    started = w.start("mem", w.brief("mem"))
    a = w.conn.execute("SELECT id FROM assignments WHERE task_id = ?", (started["task_id"],)).fetchone()[0]
    assert w.ok("mgr", "POST", f"/api/assignments/{a}/cancel", {})["cancelled_run_ids"] == [started["run_id"]]
    assert w.conn.execute("SELECT cancel_requested FROM pipeline_runs WHERE id = ?", (started["run_id"],)).fetchone()[0] == 1


def test_the_same_target_is_not_assigned_twice(w):
    _b, t = w.task("adm")
    body = {"resource_type": "agent", "resource_id": w.agent()}
    assert w.ok("mgr", "POST", f"/api/tasks/{t}/assignments", body)["status"] == "confirmed"
    assert w.call("mgr", "POST", f"/api/tasks/{t}/assignments", body).status_code == 400
    assert w.call("mgr", "POST", f"/api/tasks/{t}/delegate", {"agent_id": w.agent()}).status_code == 400


def test_supervisors_can_move_any_task(w):
    _b, t = w.task("mem")
    assert w.ok("mgr2", "PATCH", f"/api/tasks/{t}/status", {"status": "done"})["status"] == "done"
    assert w.ok("adm", "PATCH", f"/api/tasks/{t}/priority", {"priority": "high"})["priority"] == "high"
    assert w.call("mem2", "PATCH", f"/api/tasks/{t}/status", {"status": "queued"}).status_code == 403


# ---------------------------------------------------------------- 4. 결재

def test_one_direct_boss_approves_unless_the_whole_line_is_turned_on(w):
    _b, t = w.task("mem")

    def deliverable():
        d = w.conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, '초안', "
                           "'pending_review')", (t, w.ids["mem"])).lastrowid
        ids = approvals.create_approval_chain(w.conn, w.ids["mem"], "deliverable", d)
        w.conn.commit()
        return w.line(ids)

    assert deliverable() == ["mgr"]
    assert w.call("mem", "PATCH", f"/api/tasks/{t}/full-approval-line", {"enabled": True}).status_code == 403
    w.ok("mgr", "PATCH", f"/api/tasks/{t}/full-approval-line", {"enabled": True})
    assert deliverable() == ["mgr", "boss", "adm"]


def test_people_are_assigned_by_their_own_boss(w):
    _b, t = w.task("adm")
    r = w.ok("mgr2", "POST", f"/api/tasks/{t}/assignments", {"resource_type": "human", "resource_id": w.human["mem"]})
    assert r["status"] == "requested" and w.line(r["approval_ids"]) == ["mgr"]  # 요청자가 아니라 맡을 사람의 상사
    _b, t2 = w.task("adm")
    r = w.ok("mgr", "POST", f"/api/tasks/{t2}/assignments", {"resource_type": "human", "resource_id": w.human["mem"]})
    assert r["status"] == "confirmed"  # 내 부하에게는 바로


def test_escalation_goes_to_someone_who_can_decide(w):
    w.conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (w.ids["view"], w.ids["mgr"]))  # mgr의 상사는 열람 전용 계정
    w.conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (w.ids["boss"], w.ids["view"]))
    _rs, ids = w.stage(w.start("mem", w.brief("mem"))["run_id"])
    resource_lifecycle.set_escalation_days(w.conn, w.ids["adm"], 1)
    w.conn.execute("UPDATE approvals SET pending_since = datetime('now', '-3 days') WHERE id = ?", ids)
    w.conn.commit()
    assert resource_lifecycle.escalate_overdue(w.conn) == 1 and w.line(ids) == ["boss"]


def test_when_the_organisation_wants_approval_every_path_asks_for_it(w):
    w.ok("adm", "PUT", "/api/org-policy/ai-assignment", {"mode": "required"})
    _b, t = w.task("mem")
    assert w.ok("mgr", "POST", f"/api/tasks/{t}/delegate", {"agent_id": w.agent()})["status"] == "requested"
    r = w.ok("mgr", "POST", f"/api/tasks/{t}/execute-pipeline", {"pipeline_template_id": w.template})
    assert r["status"] == "approval_requested"
    assert w.call("mgr", "POST", f"/api/tasks/{t}/execute-pipeline", {"pipeline_template_id": w.template}).status_code == 409
    b = w.brief("mem")
    r = w.start("mem", b)
    assert r["status"] == "approval_requested" and w.conn.execute("SELECT COUNT(*) FROM pipeline_runs").fetchone()[0] == 0
    approval = w.conn.execute("SELECT approval_id FROM assignments WHERE id = ?", (r["assignment_id"],)).fetchone()[0]
    w.ok("mgr", "POST", f"/api/approvals/{approval}/decide", {"approve": True})
    assert w.conn.execute("SELECT actor_id FROM pipeline_runs WHERE task_id = ?", (r["task_id"],)).fetchone()[0] == w.ids["mem"]


# ---------------------------------------------------------------- 구성원의 실행

def test_members_start_their_own_requests_and_managers_start_them_in_the_requesters_name(w):
    b = w.brief("mem")
    assert w.call("mem2", "POST", f"/api/briefs/{b}/start-pipeline", {"pipeline_template_id": w.template}).status_code == 403
    assert w.call("view", "POST", f"/api/briefs/{b}/start-pipeline", {"pipeline_template_id": w.template}).status_code == 403
    assert w.call("mem", "POST", f"/api/briefs/{b}/start-pipeline", {"pipeline_template_id": 99999}).status_code == 400
    run = w.start("mem", b)["run_id"]
    assert w.call("mem", "POST", f"/api/briefs/{b}/start-pipeline", {"pipeline_template_id": w.template}).status_code == 409
    run2 = w.start("mgr", w.brief("mem"))["run_id"]
    actors = {r[0] for r in w.conn.execute("SELECT actor_id FROM pipeline_runs WHERE id IN (?, ?)", (run, run2))}
    assert actors == {w.ids["mem"]}
    assert len(w.ok("mem", "GET", "/api/my-work")) == 2


def test_members_have_a_run_limit_and_managers_do_not(w):
    assert w.call("mem", "PUT", "/api/org-policy/run-limits", {"member_daily_runs": 99}).status_code == 403
    assert w.call("adm", "PUT", "/api/org-policy/run-limits", {"member_daily_runs": -1}).status_code == 400
    w.ok("adm", "PUT", "/api/org-policy/run-limits", {"member_concurrent_runs": 1, "member_daily_runs": 2})
    first = w.start("mem", w.brief("mem"))["run_id"]
    b = w.brief("mem")
    r = w.call("mem", "POST", f"/api/briefs/{b}/start-pipeline", {"pipeline_template_id": w.template})
    assert r.status_code == 409 and "더 시작할 수 없습니다" in r.json()["detail"]
    assert b in [x["id"] for x in w.ok("mem", "GET", "/api/briefs") if x["progress"] == "waiting"]  # 요청은 남아 상사에게 간다
    w.finish(first)
    w.finish(w.start("mem", b)["run_id"])
    with pytest.raises(run_limits.RunLimitReached, match="하루 2번"):
        run_limits.check(w.conn, w.ids["mem"])
    for _ in range(3):
        w.start("mgr", w.brief("mgr"))
    w.ok("adm", "PUT", "/api/org-policy/run-limits", {"member_concurrent_runs": 0, "member_daily_runs": 0})
    run_limits.check(w.conn, w.ids["mem"])
    assert w.ok("mem", "GET", "/api/org-policy")["run_limits"] == {"member_concurrent_runs": 0, "member_daily_runs": 0}


def test_suggested_pipeline_and_roles(w):
    roles = w.ok("mem", "POST", "/api/briefs", {"raw_text": "우리 회사 신규 영업 제안서를 작성해줘. 고객은 중견 제조사"})["stub_roles"]
    assert len(roles) <= 3 and not any("개발자" in r for r in roles)
    t = brief_flow.suggested_template(w.conn, "신규 영업 제안서를 작성해줘")
    assert t is not None and "제안" in t["name"]
    assert brief_flow.suggested_template(w.conn, "x\n\n[추천 실행 방식] 보고서 파이프라인") == {"id": w.template, "name": "보고서 파이프라인"}
    assert brief_flow.suggested_template(w.conn, "점심 메뉴 골라 줘") is None
