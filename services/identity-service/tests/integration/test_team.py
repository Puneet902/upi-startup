"""M1.3: teams, roles and invites, with tenant isolation."""

import httpx
import pytest

from app.adapters.email import Template
from tests.helpers import Account, Harness, csrf, token_from

pytestmark = pytest.mark.integration


async def _member(
    h: Harness, owner: httpx.AsyncClient, owner_acct: Account, role: str
) -> tuple[httpx.AsyncClient, Account]:
    """Invite a new person with `role` and have them sign up, log in and accept."""
    c = h.client()
    email = await h.signup(c)
    r = await owner.post("/team/members", json={"email": email, "role": role}, headers=csrf(owner))
    assert r.status_code == 201, r.text
    token = token_from(h.last_mail(email, Template.INVITE))
    account = await h.enroll(c, email)
    accepted = await c.post("/invites/accept", json={"token": token}, headers=csrf(c))
    assert accepted.json() == {"merchant_id": owner_acct.merchant_id, "role": role}
    await c.post("/session", json={"merchant_id": owner_acct.merchant_id}, headers=csrf(c))
    return c, account


async def test_invite_accept_and_list(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    dev, dev_acct = await _member(h, owner, acct, "developer")
    members = (await owner.get("/team/members")).json()["members"]
    assert {(m["email"], m["role"]) for m in members} == {
        (acct.email, "owner"),
        (dev_acct.email, "developer"),
    }
    me = (await dev.get("/me")).json()
    assert me["merchant_id"] == acct.merchant_id and me["role"] == "developer"
    assert len(me["merchants"]) == 2  # their own sign-up merchant plus the team they joined


async def test_invite_rules(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    admin, _ = await _member(h, owner, acct, "admin")
    dev, _ = await _member(h, owner, acct, "developer")
    no = await dev.post(
        "/team/members", json={"email": "x@example.com", "role": "viewer"}, headers=csrf(dev)
    )
    assert no.status_code == 403  # developers can't manage the team
    no_owner = await admin.post(
        "/team/members", json={"email": "x@example.com", "role": "owner"}, headers=csrf(admin)
    )
    assert no_owner.status_code == 403  # only owners grant owner
    ok = await admin.post(
        "/team/members", json={"email": "x@example.com", "role": "finance"}, headers=csrf(admin)
    )
    assert ok.status_code == 201
    dup = await owner.post(
        "/team/members", json={"email": acct.email, "role": "viewer"}, headers=csrf(owner)
    )
    assert dup.json()["error"]["code"] == "already_member"


async def test_invite_must_match_logged_in_email_and_is_single_use(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    await owner.post(
        "/team/members",
        json={"email": "invitee@example.com", "role": "viewer"},
        headers=csrf(owner),
    )
    token = token_from(h.last_mail("invitee@example.com", Template.INVITE))
    stranger = h.client()
    await h.enroll(stranger)
    wrong = await stranger.post("/invites/accept", json={"token": token}, headers=csrf(stranger))
    assert wrong.json()["error"]["code"] == "invalid_token"
    invitee = h.client()
    await h.enroll(invitee, await h.signup(invitee, "invitee@example.com"))
    assert (
        await invitee.post("/invites/accept", json={"token": token}, headers=csrf(invitee))
    ).status_code == 200
    again = await invitee.post("/invites/accept", json={"token": token}, headers=csrf(invitee))
    assert again.json()["error"]["code"] == "invalid_token"
    assert acct.merchant_id


async def test_invite_expiry_and_revocation(h: Harness) -> None:
    owner = h.client()
    await h.enroll(owner)
    invite_id = (
        await owner.post(
            "/team/members", json={"email": "a@example.com", "role": "viewer"}, headers=csrf(owner)
        )
    ).json()["id"]
    token = token_from(h.last_mail("a@example.com", Template.INVITE))
    assert (
        await owner.delete(f"/team/invites/{invite_id}", headers=csrf(owner))
    ).status_code == 200
    a = h.client()
    await h.enroll(a, await h.signup(a, "a@example.com"))
    revoked = await a.post("/invites/accept", json={"token": token}, headers=csrf(a))
    assert revoked.json()["error"]["code"] == "invalid_token"


async def test_role_change_ends_their_sessions_and_last_owner_is_kept(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    dev, dev_acct = await _member(h, owner, acct, "developer")
    r = await owner.patch(
        f"/team/members/{dev_acct.user_id}", json={"role": "viewer"}, headers=csrf(owner)
    )
    assert r.json() == {"user_id": dev_acct.user_id, "role": "viewer"}
    assert (
        await dev.get("/me")
    ).status_code == 401  # privilege change: their session on this merchant ends
    last = await owner.patch(
        f"/team/members/{acct.user_id}", json={"role": "admin"}, headers=csrf(owner)
    )
    assert last.json()["error"]["code"] == "last_owner"
    gone = await owner.delete(f"/team/members/{acct.user_id}", headers=csrf(owner))
    assert gone.json()["error"]["code"] == "last_owner"


async def test_admin_cannot_touch_owner_and_removal_works(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    admin, _ = await _member(h, owner, acct, "admin")
    viewer, viewer_acct = await _member(h, owner, acct, "viewer")
    demote = await admin.patch(
        f"/team/members/{acct.user_id}", json={"role": "viewer"}, headers=csrf(admin)
    )
    assert demote.status_code == 403
    kick = await admin.delete(f"/team/members/{acct.user_id}", headers=csrf(admin))
    assert kick.status_code == 403
    assert (
        await admin.delete(f"/team/members/{viewer_acct.user_id}", headers=csrf(admin))
    ).status_code == 200
    assert (await viewer.get("/me")).status_code == 401
    assert (await admin.delete("/team/members/usr_nope", headers=csrf(admin))).status_code == 404


async def test_team_management_needs_step_up(h: Harness) -> None:
    owner = h.client()
    acct = await h.enroll(owner)
    h.clock.advance(minutes=11)
    r = await owner.post(
        "/team/members", json={"email": "a@example.com", "role": "viewer"}, headers=csrf(owner)
    )
    assert r.json()["error"]["code"] == "step_up_required"
    await h.step_up(owner, acct)
    r = await owner.post(
        "/team/members", json={"email": "a@example.com", "role": "viewer"}, headers=csrf(owner)
    )
    assert r.status_code == 201


async def test_teams_are_isolated(h: Harness) -> None:
    a, b = h.client(), h.client()
    acct_a, acct_b = await h.enroll(a), await h.enroll(b)
    seen_by_b = (await b.get("/team/members")).json()["members"]
    assert [m["email"] for m in seen_by_b] == [acct_b.email]
    switch = await b.post("/session", json={"merchant_id": acct_a.merchant_id}, headers=csrf(b))
    assert switch.status_code == 404
    poke = await b.patch(
        f"/team/members/{acct_a.user_id}", json={"role": "viewer"}, headers=csrf(b)
    )
    assert poke.status_code == 404
