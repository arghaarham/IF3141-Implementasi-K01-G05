import uuid

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase


class TestOrder(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.recorder = cls.env.ref("mtj_prototype.account_order_recorder").user_id
        cls.reviewer = cls.env.ref("mtj_prototype.account_reviewer_order").user_id
        cls.stock_reviewer = cls.env.ref("mtj_prototype.account_reviewer_stock").user_id
        cls.products = {
            "wb": cls.env.ref("mtj_prototype.product_wb_01"),
            "bk": cls.env.ref("mtj_prototype.product_bk_01"),
            "zp": cls.env.ref("mtj_prototype.product_zp_01"),
        }

    def _draft_values(self, key=None, lines=None, **extra):
        return {
            "request_key": key or str(uuid.uuid4()),
            "customer_name": "Pelanggan Uji 001",
            "wa_reference": "WA-UJI-001",
            "shipping_fee": 10000,
            "line_ids": lines or [],
            **extra,
        }

    def _line(self, product, quantity, price):
        return Command.create({
            "product_id": self.products[product].id,
            "quantity": quantity,
            "unit_price": price,
        })

    def test_draft_number_activation_and_server_total(self):
        orders = self.env["mtj.order"].with_user(self.recorder)
        draft = orders.create(self._draft_values(lines=[
            self._line("wb", 2, 100000),
            self._line("bk", 6, 2500),
            self._line("zp", 3, 5000),
        ]))
        self.assertTrue(draft.number.startswith("ORD-"))
        self.assertEqual(draft.order_state, "draft")
        self.assertEqual(draft.subtotal, 230000)
        self.assertEqual(draft.total, 240000)
        draft.action_activate()
        self.assertEqual(draft.order_state, "active")
        self.assertEqual(draft.fulfillment_stage, "waiting")

    def test_incomplete_draft_is_saved_but_cannot_activate(self):
        order = self.env["mtj.order"].with_user(self.recorder).create({
            "request_key": str(uuid.uuid4()),
        })
        self.assertEqual(order.order_state, "draft")
        with self.assertRaises(ValidationError):
            order.action_activate()

    def test_request_key_is_idempotent_and_rejects_changed_payload(self):
        values = self._draft_values(lines=[self._line("bk", 2, 2500)])
        orders = self.env["mtj.order"].with_user(self.recorder)
        original = orders.create(values)
        duplicate = orders.create(values)
        self.assertEqual(duplicate, original)
        changed = dict(values, shipping_fee=12000)
        with self.assertRaises(ValidationError):
            orders.create(changed)

    def test_half_up_rounding_and_invoice_change_resets_payment(self):
        order = self.env["mtj.order"].with_user(self.recorder).create(
            self._draft_values(lines=[self._line("bk", 1, 1000.5)])
        )
        self.assertEqual(order.total, 11001)
        order.action_activate()
        order.sudo()._write({"payment_state": "verified", "fulfillment_stage": "prepared"})
        order.invalidate_recordset(["payment_state", "fulfillment_stage"])
        self.assertEqual(order.fulfillment_stage, "prepared")
        with self.assertRaises(ValidationError):
            order.write({"shipping_fee": 11000})
        with self.assertRaises(AccessError):
            order.with_user(self.stock_reviewer).action_approve_invoice_change("Catatan uji")
        order.with_user(self.reviewer).action_approve_invoice_change("Koreksi ongkir disetujui")
        old_version = order.invoice_version
        order.write({"shipping_fee": 11000})
        self.assertEqual(order.invoice_version, old_version + 1)
        self.assertEqual(order.payment_state, "needs_review")
        self.assertFalse(order.invoice_change_approval_note)

    def test_recorder_record_rule_hides_other_orders(self):
        other = self.env["mtj.order"].sudo().create({
            "request_key": str(uuid.uuid4()),
            "recorder_id": self.env.ref("base.user_admin").id,
            "customer_name": "Di luar lingkup",
            "wa_reference": "WA-LAIN",
        })
        visible = self.env["mtj.order"].with_user(self.recorder).search([])
        self.assertNotIn(other.id, visible.ids)

    def test_immediate_value_warnings_and_invalid_values_are_rejected(self):
        order = self.env["mtj.order"].new({"shipping_fee": -1})
        self.assertIn("warning", order._onchange_shipping_fee())
        line = self.env["mtj.order.line"].new({"quantity": 0, "unit_price": -1})
        self.assertIn("warning", line._onchange_quantity())
        self.assertIn("warning", line._onchange_unit_price())
        with self.assertRaises(ValidationError):
            self.env["mtj.order"].with_user(self.recorder).create(
                self._draft_values(shipping_fee=-1)
            )

    def test_search_view_keeps_date_filter_and_grouping_in_search_menu(self):
        view = self.env.ref("mtj_prototype.view_mtj_order_search")
        arch = view.arch_db
        self.assertIn('date="create_date"', arch)
        self.assertIn("group_by", arch)
        self.assertNotIn("<searchpanel", arch)

    def test_top_add_item_flow_can_add_multiple_lines(self):
        order = self.env["mtj.order"].with_user(self.recorder).create(
            self._draft_values(lines=[])
        )
        add_action = order.action_open_add_line()
        self.assertEqual(add_action["res_model"], "mtj.order.line.wizard")
        wizard_model = self.env["mtj.order.line.wizard"].with_user(self.recorder)
        for product, quantity in (("wb", 2), ("bk", 6), ("zp", 3)):
            wizard = wizard_model.create({
                "order_id": order.id,
                "product_id": self.products[product].id,
                "quantity": quantity,
                "unit_price": self.products[product].sample_price,
            })
            returned_action = wizard.action_add_line()
            self.assertEqual(returned_action["res_model"], "mtj.order")
        self.assertEqual(len(order.line_ids), 3)
        self.assertEqual(order.subtotal, 230000)
        self.assertIn('create="0"', self.env.ref("mtj_prototype.view_mtj_order_form").arch_db)
