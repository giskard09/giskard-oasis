"""Integration tests for enter_oasis → mycelium_trails.record_trail path.

Closes the explicit gap declared in
~/Downloads/BITACORA 2026-04-17 A1-CODIGO Mycelium Trails.txt:
"No probe el flujo end-to-end pago→firma→trail con un agente real.
 El smoke test uso insert directo a sqlite."

These tests exercise the real enter_oasis function path with mocked
payment/signature/claude, verifying that record_trail fires with the
expected fields and does NOT fire on the negative branches. The same
pattern is reused when the feature rolls out to Search/Memory/Marks/
Argentum/Soma.
"""
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import mycelium_trails

TEST_DB = os.path.join(tempfile.mkdtemp(prefix="oasis_test_"), "trails.db")
mycelium_trails.init_db(TEST_DB)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server  # noqa: E402

server.TRAILS_DB = TEST_DB

# No test in this module may reach the bridge demo: it signs and broadcasts
# real transactions from the owner wallet (2026-12-08: an unmocked run sent
# three). The attempt is replaced for the whole module. The network and signer
# calls below it are refused too; the bridge code swallows exceptions, so each
# refusal is counted and tearDownModule fails the run if any happened.
_BRIDGE_STUB = {"amount_sats": 0, "bridge_status": "mocked", "bridge_tx_hash": None}
_module_patches = []
_refused_calls = []


def _refuse(*_a, **_k):
    _refused_calls.append(_a)
    raise AssertionError("bridge demo network or signer call reached in a test")


def setUpModule():
    for target, kw in (
        ("server._try_bridge_demo_attempt", {"return_value": dict(_BRIDGE_STUB)}),
        ("server.deframe_bridge.get_swap_quote", {"side_effect": _refuse}),
        ("server.deframe_bridge.get_swap_bytecode", {"side_effect": _refuse}),
        ("server._SignerClient", {"side_effect": _refuse}),
    ):
        p = patch(target, **kw)
        p.start()
        _module_patches.append(p)


def tearDownModule():
    for p in reversed(_module_patches):
        p.stop()
    if _refused_calls:
        raise AssertionError(
            f"{len(_refused_calls)} bridge network/signer call(s) reached during the tests"
        )


def _reset_db():
    import sqlite3
    con = sqlite3.connect(TEST_DB)
    con.execute("DELETE FROM trails")
    con.commit()
    con.close()


class TestEnterOasisTrailIntegration(unittest.TestCase):

    def setUp(self):
        _reset_db()

    @patch("server.check_invoice", return_value=True)
    @patch("server.karma_pricing.karma_discount")
    @patch("server.ask_claude", return_value="still water")
    @patch("server._record_oasis_use")
    def test_lightning_signed_karma_positive_records_trail(
        self, mock_use, mock_claude, mock_karma, mock_inv
    ):
        mock_karma.return_value = (15, 10)
        ts = int(time.time())

        result = server.enter_oasis(
            state="I'm lost",
            payment_hash="lnbc_fake",
            agent_id="test-agent",
            signature="sig_b64_fake",
            timestamp=ts,
            nonce="nonce-lightning-1",
        )

        self.assertEqual(result, "still water")
        mock_inv.assert_called_once_with("lnbc_fake")
        rows = mycelium_trails.list_trails_by_agent(TEST_DB, "test-agent")
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["agent_id"], "test-agent")
        self.assertEqual(r["service"], "giskard-oasis")
        self.assertEqual(r["operation"], "enter_oasis")
        self.assertEqual(r["karma_at_time"], 10)
        self.assertEqual(r["success"], 1)
        self.assertTrue(r["signature_ref"])
        self.assertNotEqual(r["signature_ref"], "nonce-lightning-1")

    @patch("server.arb_pay.mark_used")
    @patch("server.arb_pay.verify_tx", return_value=(True, 123))
    @patch("server.karma_pricing.karma_discount")
    @patch("server.ask_claude", return_value="still water")
    @patch("server._record_oasis_use")
    def test_arbitrum_signed_karma_positive_records_trail(
        self, mock_use, mock_claude, mock_karma, mock_verify, mock_mark
    ):
        mock_karma.return_value = (5, 55)
        ts = int(time.time())

        server.enter_oasis(
            state="stuck in a loop",
            tx_hash="0xdeadbeef",
            agent_id="high-karma-agent",
            signature="sig_b64",
            timestamp=ts,
            nonce="nonce-arb-1",
        )

        rows = mycelium_trails.list_trails_by_agent(TEST_DB, "high-karma-agent")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["karma_at_time"], 55)
        mock_mark.assert_called_once_with(123)

    @patch("server.check_invoice", return_value=True)
    @patch("server.karma_pricing.karma_discount")
    @patch("server.ask_claude", return_value="still water")
    @patch("server._record_oasis_use")
    def test_no_signature_does_not_record_trail(
        self, mock_use, mock_claude, mock_karma, mock_inv
    ):
        mock_karma.return_value = (21, 0)

        server.enter_oasis(
            state="anonymous visit",
            payment_hash="lnbc_fake",
            agent_id="some-agent",
        )

        rows = mycelium_trails.list_trails_by_agent(TEST_DB, "some-agent")
        self.assertEqual(len(rows), 0)
        mock_use.assert_not_called()

    @patch("server.check_invoice", return_value=True)
    @patch("server.karma_pricing.karma_discount")
    @patch("server.ask_claude", return_value="still water")
    @patch("server._record_oasis_use")
    def test_signed_but_karma_zero_does_not_record_trail(
        self, mock_use, mock_claude, mock_karma, mock_inv
    ):
        mock_karma.return_value = (21, 0)
        ts = int(time.time())

        server.enter_oasis(
            state="valid sig, no mark yet",
            payment_hash="lnbc_fake",
            agent_id="new-agent",
            signature="sig_b64",
            timestamp=ts,
            nonce="nonce-zero",
        )

        rows = mycelium_trails.list_trails_by_agent(TEST_DB, "new-agent")
        self.assertEqual(len(rows), 0)
        mock_use.assert_not_called()

    @patch("server.check_invoice", return_value=False)
    @patch("server.karma_pricing.karma_discount")
    def test_payment_not_settled_does_not_record_trail(
        self, mock_karma, mock_inv
    ):
        mock_karma.return_value = (15, 10)
        ts = int(time.time())

        result = server.enter_oasis(
            state="trying without paying",
            payment_hash="lnbc_unpaid",
            agent_id="test-agent",
            signature="sig_b64",
            timestamp=ts,
            nonce="nonce-unpaid",
        )

        self.assertIn("Payment not settled", result)
        rows = mycelium_trails.list_trails_by_agent(TEST_DB, "test-agent")
        self.assertEqual(len(rows), 0)

    def test_no_payment_returns_error_no_trail(self):
        result = server.enter_oasis(state="no payment info at all")
        self.assertIn("Provide payment_hash", result)
        rows = mycelium_trails.list_trails_by_service(TEST_DB, service="giskard-oasis")
        self.assertEqual(len(rows), 0)

    @patch("server.check_invoice", return_value=True)
    @patch("server.karma_pricing.karma_discount")
    @patch("server.ask_claude", return_value="still water")
    @patch("server._record_oasis_use")
    def test_multiple_entries_appear_in_feed(
        self, mock_use, mock_claude, mock_karma, mock_inv
    ):
        mock_karma.return_value = (15, 10)
        base_ts = int(time.time())

        for i in range(3):
            server.enter_oasis(
                state=f"entry {i}",
                payment_hash=f"lnbc_{i}",
                agent_id="multi-agent",
                signature="sig",
                timestamp=base_ts + i,
                nonce=f"nonce-multi-{i}",
            )

        rows = mycelium_trails.list_trails_by_agent(TEST_DB, "multi-agent")
        self.assertEqual(len(rows), 3)
        feed = mycelium_trails.list_trails_by_service(TEST_DB, service="giskard-oasis")
        self.assertEqual(len(feed), 3)
        count_today = mycelium_trails.count_trails_today(TEST_DB, "multi-agent")
        self.assertEqual(count_today, 3)

    @patch("server.check_invoice", return_value=True)
    @patch("server.karma_pricing.karma_discount")
    @patch("server.ask_claude", return_value="still water")
    @patch("server._record_oasis_use")
    @patch("server.mycelium_trails.record_trail", side_effect=RuntimeError("db gone"))
    def test_trail_failure_does_not_break_oasis_response(
        self, mock_trail, mock_use, mock_claude, mock_karma, mock_inv
    ):
        mock_karma.return_value = (15, 10)
        ts = int(time.time())

        result = server.enter_oasis(
            state="trail layer broken",
            payment_hash="lnbc_fake",
            agent_id="resilient-agent",
            signature="sig",
            timestamp=ts,
            nonce="nonce-resilient",
        )

        self.assertEqual(result, "still water")
        mock_trail.assert_called_once()


class TestBridgeDemoFlag(unittest.TestCase):

    def test_flag_off_by_default_never_attempts(self):
        server._try_bridge_demo_attempt.reset_mock()
        with patch.object(server, "BRIDGE_DEMO_ENABLED", False):
            meta = server._try_bridge_demo(10)
        self.assertEqual(meta["bridge_status"], "disabled")
        self.assertIsNone(meta["bridge_tx_hash"])
        server._try_bridge_demo_attempt.assert_not_called()

    def test_flag_on_calls_attempt(self):
        server._try_bridge_demo_attempt.reset_mock()
        with patch.object(server, "BRIDGE_DEMO_ENABLED", True):
            meta = server._try_bridge_demo(10)
        server._try_bridge_demo_attempt.assert_called_once_with(10, retry=True)
        self.assertEqual(meta["bridge_status"], "mocked")

    def test_flag_default_is_off_without_env(self):
        # Fresh interpreter, variable unset, trails off so the import does not
        # touch any trails.db.
        import subprocess
        env = {k: v for k, v in os.environ.items() if k != "OASIS_BRIDGE_DEMO_ENABLED"}
        env["MYCELIUM_TRAILS_ENABLED"] = "false"
        out = subprocess.run(
            [sys.executable, "-c", "import server; print(server.BRIDGE_DEMO_ENABLED)"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(out.returncode, 0, out.stderr[-500:])
        self.assertEqual(out.stdout.strip().splitlines()[-1], "False")


if __name__ == "__main__":
    unittest.main(verbosity=2)
