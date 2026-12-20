"""Auth rules for every /api route, without calling LINE or Supabase."""
import ast
import os
import unittest
from pathlib import Path
from unittest import mock

from flask import Flask, jsonify, request

import auth


def make_app():
    app = Flask(__name__)

    @app.errorhandler(PermissionError)
    def unauthorized(error):
        return jsonify(message=str(error)), 401

    @app.get("/who")
    def who():
        return jsonify(user=auth.verify_user(request, request.args.get("user_id")))

    return app


def line_profile(user_id, status=200):
    response = mock.Mock(status_code=status)
    response.json.return_value = {"userId": user_id}
    return mock.patch.object(auth.requests, "get", return_value=response)


class VerifyUserTest(unittest.TestCase):
    def setUp(self):
        auth._failures.clear()
        auth._token_cache.clear()
        self.env = mock.patch.dict(os.environ, {"ADMIN_PIN": "1234"})
        self.env.start()
        self.client = make_app().test_client()

    def tearDown(self):
        self.env.stop()

    def get(self, user_id, headers=None, ip="1.1.1.1"):
        query = "" if user_id is None else f"?user_id={user_id}"
        return self.client.get(f"/who{query}", headers=headers or {}, environ_base={"REMOTE_ADDR": ip})

    def test_no_credentials_is_rejected(self):
        self.assertEqual(self.get("admin").status_code, 401)
        self.assertEqual(self.get("Uabc").status_code, 401)

    def test_missing_user_id_is_rejected_even_with_pin(self):
        self.assertEqual(self.get(None, {"X-Admin-Pin": "1234"}).status_code, 401)

    def test_admin_pin_can_act_as_admin_and_line_users(self):
        for user in ("admin", "Uabc"):
            res = self.get(user, {"X-Admin-Pin": "1234"})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json["user"], user)

    def test_wrong_pin_is_rejected(self):
        self.assertEqual(self.get("admin", {"X-Admin-Pin": "0000"}).status_code, 401)

    def test_unset_admin_pin_never_matches(self):
        with mock.patch.dict(os.environ, {"ADMIN_PIN": ""}):
            self.assertEqual(self.get("admin", {"X-Admin-Pin": ""}).status_code, 401)
            self.assertEqual(self.get("admin", {"X-Admin-Pin": "x"}).status_code, 401)

    def test_pin_lockout_after_repeated_failures(self):
        for _ in range(auth.MAX_PIN_FAILURES):
            self.get("admin", {"X-Admin-Pin": "0000"})
        locked = self.get("admin", {"X-Admin-Pin": "1234"})
        self.assertEqual(locked.status_code, 401)
        self.assertIn("15", locked.json["message"])
        # another client is unaffected
        self.assertEqual(self.get("admin", {"X-Admin-Pin": "1234"}, ip="2.2.2.2").status_code, 200)

    def test_line_token_must_match_user(self):
        with line_profile("Uabc"):
            self.assertEqual(self.get("Uabc", {"Authorization": "Bearer t"}).status_code, 200)
            self.assertEqual(self.get("Uother", {"Authorization": "Bearer t"}).status_code, 401)

    def test_verified_token_is_cached(self):
        with line_profile("Uabc") as get:
            for _ in range(3):
                self.assertEqual(self.get("Uabc", {"Authorization": "Bearer t"}).status_code, 200)
            self.assertEqual(get.call_count, 1)
            # cached token still cannot act as a different user
            self.assertEqual(self.get("Uother", {"Authorization": "Bearer t"}).status_code, 401)

    def test_rejected_token_is_not_cached(self):
        with line_profile(None, status=401) as get:
            self.get("Uabc", {"Authorization": "Bearer bad"})
            self.get("Uabc", {"Authorization": "Bearer bad"})
            self.assertEqual(get.call_count, 2)

    def test_cached_token_expires(self):
        with line_profile("Uabc") as get, mock.patch.object(auth.time, "monotonic", return_value=1000.0):
            self.get("Uabc", {"Authorization": "Bearer t"})
        with line_profile("Uabc") as get, mock.patch.object(auth.time, "monotonic", return_value=1000.0 + auth.TOKEN_CACHE_SECONDS + 1):
            self.get("Uabc", {"Authorization": "Bearer t"})
            self.assertEqual(get.call_count, 1)

    def test_line_token_cannot_act_as_admin(self):
        with line_profile("admin"):
            self.assertEqual(self.get("admin", {"Authorization": "Bearer t"}).status_code, 401)

    def test_invalid_line_token_is_rejected(self):
        with line_profile(None, status=401):
            self.assertEqual(self.get("Uabc", {"Authorization": "Bearer bad"}).status_code, 401)

    def test_line_outage_is_rejected_not_crashing(self):
        with mock.patch.object(auth.requests, "get", side_effect=auth.requests.ConnectionError()):
            self.assertEqual(self.get("Uabc", {"Authorization": "Bearer t"}).status_code, 401)


class AdminSessionTest(unittest.TestCase):
    def setUp(self):
        auth._failures.clear()
        env = mock.patch.dict(os.environ, {"ADMIN_PIN": "1234", "SUPABASE_SERVICE_ROLE_KEY": "server-secret"})
        env.start()
        self.addCleanup(env.stop)
        store = mock.patch.object(auth, "_pin_store", return_value=None)
        self.store = store.start()
        self.addCleanup(store.stop)
        app = make_app()

        @app.post("/session")
        def session():
            auth.verify_user(request, request.args.get("user_id"))
            return jsonify(session=auth.new_admin_session(request)[0])

        self.client = app.test_client()

    def login(self):
        return self.client.post("/session?user_id=admin", headers={"X-Admin-Pin": "1234"}).json["session"]

    def status(self, token, user="admin", **extra):
        return self.client.get(f"/who?user_id={user}", headers={"X-Admin-Session": token, **extra}).status_code

    def test_session_works_without_pin_or_database(self):
        token = self.login()
        self.store.reset_mock()
        self.assertEqual(self.status(token), 200)
        self.assertEqual(self.status(token, "Uabc"), 200)
        self.store.assert_not_called()

    def test_tampered_or_malformed_session_is_rejected(self):
        expires, signature = self.login().split(".")
        for bad in (f"{int(expires) + 1}.{signature}", f"{expires}.", expires, "x.y", "." + signature, f"{expires}.0"):
            self.assertEqual(self.status(bad), 401, bad)

    def test_session_expires(self):
        token = self.login()
        later = auth.time.time() + auth.SESSION_SECONDS + 1
        with mock.patch.object(auth.time, "time", return_value=later):
            self.assertEqual(self.status(token), 401)

    def test_changing_pin_signs_devices_out(self):
        token = self.login()
        with mock.patch.dict(os.environ, {"ADMIN_PIN": "9999"}):
            self.assertEqual(self.status(token), 401)

    def test_session_does_not_excuse_a_wrong_pin(self):
        self.assertEqual(self.status(self.login(), **{"X-Admin-Pin": "0000"}), 401)

    def test_only_the_pin_can_create_a_session(self):
        res = self.client.post("/session?user_id=admin", headers={"X-Admin-Session": self.login()})
        self.assertEqual(res.status_code, 401)
        with line_profile("Uabc"):
            res = self.client.post("/session?user_id=Uabc", headers={"Authorization": "Bearer t"})
        self.assertEqual(res.status_code, 401)

    def test_no_server_secret_means_no_session(self):
        token = self.login()
        with mock.patch.dict(os.environ, {"SUPABASE_SERVICE_ROLE_KEY": ""}):
            self.assertIsNone(self.login())
            self.assertEqual(self.status(token), 401)


class FakeTable:
    def __init__(self, rows): self.rows, self.filters, self.op = rows, {}, "select"
    def select(self, *_): return self
    def limit(self, *_): return self
    def eq(self, k, v): self.filters[k] = v; return self
    def upsert(self, row, on_conflict=None): self.op, self.row = "upsert", row; return self
    def delete(self): self.op = "delete"; return self

    def execute(self):
        from types import SimpleNamespace
        if self.op == "upsert":
            self.rows[self.row["client_key"]] = dict(self.row)
            return SimpleNamespace(data=[self.row])
        key = self.filters.get("client_key")
        if self.op == "delete":
            self.rows.pop(key, None)
            return SimpleNamespace(data=[])
        return SimpleNamespace(data=[self.rows[key]] if key in self.rows else [])


class PinStoreTest(unittest.TestCase):
    """Wrong-PIN counts kept in the database survive a fresh instance (empty memory)."""

    def test_lockout_survives_new_instance(self):
        rows = {}
        db = mock.Mock()
        db.table.side_effect = lambda name: FakeTable(rows)
        with mock.patch.object(auth, "_pin_store", return_value=db), mock.patch.dict(os.environ, {"ADMIN_PIN": "1234"}):
            client = make_app().test_client()
            for _ in range(auth.MAX_PIN_FAILURES):
                auth._failures.clear()  # simulate each request on a new instance
                client.get("/who?user_id=admin", headers={"X-Admin-Pin": "0000"})
            auth._failures.clear()
            self.assertEqual(client.get("/who?user_id=admin", headers={"X-Admin-Pin": "1234"}).status_code, 401)
            self.assertEqual(len(rows), 1)
            self.assertNotIn(".", next(iter(rows)))  # stored key is a hash, not the IP


class RoutesUseVerifyUserTest(unittest.TestCase):
    def test_every_api_route_calls_verify_user(self):
        tree = ast.parse((Path(__file__).resolve().parent.parent / "app.py").read_text(encoding="utf-8"))
        checked = 0
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            routes = [d for d in node.decorator_list if isinstance(d, ast.Call)
                      and getattr(d.func, "attr", "") == "route"
                      and isinstance(d.args[0], ast.Constant) and d.args[0].value.startswith("/api/")]
            if not routes:
                continue
            checked += 1
            calls = {getattr(n.func, "id", None) for n in ast.walk(node) if isinstance(n, ast.Call)}
            self.assertIn("verify_user", calls, node.name)
            source = ast.unparse(node)
            self.assertNotIn("'admin')", source, f"{node.name} still defaults to admin")
        self.assertEqual(checked, 10)


if __name__ == "__main__":
    unittest.main()
