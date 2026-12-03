from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestOrderSeed(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.recorder = ref("mtj_prototype.account_order_recorder").user_id
        cls.payment = ref("mtj_prototype.account_payment_reviewer").user_id
        cls.fulfillment = ref("mtj_prototype.account_fulfillment").user_id
        cls.reviewer = ref("mtj_prototype.account_reviewer_order").user_id
        cls.orders = {
            number: cls.env["mtj.order"].search([("number", "=", number)])
            for number in ("ORD-UJI-001", "ORD-UJI-002", "ORD-UJI-003")
        }

    def test_seed_orders_exist_with_expected_states(self):
        for number, order in self.orders.items():
            with self.subTest(number=number):
                self.assertEqual(len(order), 1)
        first = self.orders["ORD-UJI-001"]
        self.assertEqual(first, self.env.ref("mtj_prototype.order_seed_uji_001"))
        self.assertEqual(first.customer_name, "Pelanggan Uji 001")
        self.assertEqual(first.wa_reference, "WA-UJI-001")
        self.assertEqual(first.subtotal, 230000)
        self.assertEqual(first.total, 240000)
        self.assertEqual(
            sorted((line.sku_snapshot, line.quantity, line.unit_price) for line in first.line_ids),
            [("BK-01", 6, 2500), ("WB-01", 2, 100000), ("ZP-01", 3, 5000)],
        )
        self.assertEqual(
            (first.order_state, first.payment_state, first.fulfillment_stage),
            ("active", "unverified", "waiting"),
        )
        self.assertEqual(first.recorder_id, self.recorder)
        self.assertEqual(first.payment_reviewer_id, self.payment)
        self.assertEqual(first.fulfillment_user_id, self.fulfillment)
        self.assertEqual(first.coordinator_id, self.reviewer)
        held = self.orders["ORD-UJI-002"]
        self.assertEqual((held.order_state, held.fulfillment_stage), ("on_hold", "waiting"))
        decision = held.operation_ids.filtered(lambda event: event.kind == "decision")
        self.assertEqual(decision.decision, "approved")
        self.assertEqual(decision.actor_id, self.reviewer)
        self.assertEqual(self.orders["ORD-UJI-003"].order_state, "active")

    def test_seed_history_uses_business_actors(self):
        first = self.orders["ORD-UJI-001"]
        activation = self.env["mtj.audit.event"].sudo().search([
            ("res_model", "=", "mtj.order"),
            ("res_id", "=", first.id),
            ("action", "=", "Aktifkan pesanan"),
        ])
        self.assertEqual(activation.actor_id, self.recorder)
        self.assertEqual(activation.scope, "order")

    def test_out_of_scope_seed_order_is_rejected(self):
        outside = self.orders["ORD-UJI-003"]
        for user in (self.recorder, self.payment, self.fulfillment):
            with self.subTest(user=user.login):
                self.assertFalse(
                    self.env["mtj.order"].with_user(user).search([("number", "=", "ORD-UJI-003")])
                )
                with self.assertRaises(AccessError):
                    outside.with_user(user).read(["number"])
        with self.assertRaises(AccessError):
            outside.with_user(self.payment)._record_payment("PAY-UJI-01", 10000 + 10000, "match", 1)
        visible = self.env["mtj.order"].with_user(self.recorder).search(
            [("number", "in", list(self.orders))]
        ).mapped("number")
        self.assertEqual(sorted(visible), ["ORD-UJI-001", "ORD-UJI-002"])
