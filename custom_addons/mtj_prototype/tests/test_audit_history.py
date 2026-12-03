import json

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase

IMMUTABLE = "tidak dapat diubah atau dihapus"
REQUIRED_SCOPED_MODELS = {"mtj.account.assignment", "mtj.product", "mtj.uom.mapping"}
VALID_SCOPES = {"order", "stock", "technical"}


class TestAuditHistory(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.admin = ref("mtj_prototype.account_technical_admin").user_id
        cls.order_reviewer = ref("mtj_prototype.account_reviewer_order").user_id
        cls.stock_reviewer = ref("mtj_prototype.account_reviewer_stock").user_id
        cls.operational_users = (
            ref("mtj_prototype.account_order_recorder").user_id
            | ref("mtj_prototype.account_payment_reviewer").user_id
            | ref("mtj_prototype.account_fulfillment").user_id
            | ref("mtj_prototype.account_stock_operator").user_id
        )
        cls.all_users = (
            cls.admin | cls.order_reviewer | cls.stock_reviewer | cls.operational_users
        )
        cls.Audit = cls.env["mtj.audit.event"]
        cls.order_event = cls._synthetic_event("mtj.order", "order", "Ubah status pesanan")
        cls.stock_event = cls._synthetic_event(
            "mtj.stock.session", "stock", "Tutup sesi persediaan"
        )
        cls.account_events = cls.Audit.sudo().search(
            [("res_model", "=", "mtj.account.assignment")]
        )
        cls.synthetic = cls.order_event | cls.stock_event

    @classmethod
    def _synthetic_event(cls, res_model, scope, action):
        # ID yang pasti belum dipakai: data seed (misalnya ORD-UJI-001) dapat memakai ID 1
        missing_id = (cls.env[res_model].sudo().search([], order="id desc", limit=1).id or 0) + 1000
        return cls.Audit.sudo().create({
            "res_model": res_model,
            "res_id": missing_id,
            "actor_id": cls.order_reviewer.id,
            "occurred_at": fields.Datetime.now(),
            "action": action,
            "scope": scope,
            "old_values": {"status": "draf"},
            "new_values": {"status": "dikonfirmasi"},
            "reason": "Data sintetis pengujian",
        })

    def _visible(self, user, events):
        return self.Audit.with_user(user).search([("id", "in", events.ids)])

    def test_explicit_scope_and_missing_source_name(self):
        self.assertEqual(self.order_event.scope, "order")
        self.assertEqual(self.stock_event.scope, "stock")
        self.assertEqual(self.order_event.res_name, "(catatan tidak ditemukan)")

    def test_reviewers_only_see_their_scope(self):
        everything = self.synthetic | self.account_events
        self.assertEqual(self._visible(self.order_reviewer, everything), self.order_event)
        self.assertEqual(self._visible(self.stock_reviewer, everything), self.stock_event)
        self.assertEqual(
            self.order_event.with_user(self.order_reviewer).read(["action"])[0]["action"],
            "Ubah status pesanan",
        )
        with self.assertRaises(AccessError):
            self.stock_event.with_user(self.order_reviewer).read(["action"])
        with self.assertRaises(AccessError):
            self.order_event.with_user(self.stock_reviewer).read(["action"])
        with self.assertRaises(AccessError):
            self.account_events[:1].with_user(self.order_reviewer).read(["action"])

    def test_admin_sees_technical_scope_only(self):
        self.assertTrue(self.account_events)
        self.assertEqual(set(self.account_events.mapped("scope")), {"technical"})
        visible = self._visible(self.admin, self.synthetic | self.account_events)
        self.assertEqual(visible, self.account_events)
        for event in self.synthetic:
            with self.assertRaises(AccessError):
                event.with_user(self.admin).read(["action"])

    def test_operational_roles_cannot_read_history_or_see_menu(self):
        audit_menu = self.env.ref("mtj_prototype.menu_mtj_audit")
        reporting_menu = self.env.ref("mtj_prototype.menu_mtj_reporting")
        recap_order_menu = self.env.ref("mtj_prototype.menu_mtj_recap_order")
        recorder = self.env.ref("mtj_prototype.account_order_recorder").user_id
        Menu = self.env["ir.ui.menu"]
        for user in self.operational_users:
            with self.assertRaises(AccessError):
                self.Audit.with_user(user).search([])
            with self.assertRaises(AccessError):
                self.order_event.with_user(user).read(["action"])
            visible_menus = Menu.with_user(user)._visible_menu_ids()
            self.assertNotIn(audit_menu.id, visible_menus)
            if user == recorder:
                self.assertIn(recap_order_menu.id, visible_menus)
            else:
                self.assertNotIn(reporting_menu.id, visible_menus)
        for user in self.admin | self.order_reviewer | self.stock_reviewer:
            self.assertIn(audit_menu.id, Menu.with_user(user)._visible_menu_ids())

    def test_events_are_append_only_even_with_sudo(self):
        event = self.order_event
        for user in self.all_users:
            with self.assertRaisesRegex(UserError, IMMUTABLE):
                event.with_user(user).write({"action": "Uji perubahan ilegal"})
            with self.assertRaisesRegex(UserError, IMMUTABLE):
                event.with_user(user).unlink()
        with self.assertRaisesRegex(UserError, IMMUTABLE):
            event.sudo().write({"action": "Uji perubahan ilegal"})
        with self.assertRaisesRegex(UserError, IMMUTABLE):
            self.synthetic.sudo().unlink()
        self.assertTrue(event.exists())
        self.assertEqual(event.action, "Ubah status pesanan")

    def test_record_sets_technical_scope_name_and_readable_json(self):
        account = self.env.ref("mtj_prototype.account_order_recorder").with_user(self.admin)
        account.write({"active": False})
        event = self.Audit.with_user(self.admin).search([
            ("res_model", "=", "mtj.account.assignment"), ("res_id", "=", account.id),
        ], limit=1)
        self.assertEqual(event.action, "Ubah penugasan akun")
        self.assertEqual(event.scope, "technical")
        self.assertEqual(event.res_name, account.name)
        self.assertEqual(json.loads(event.old_values_text), event.old_values)
        self.assertTrue(json.loads(event.old_values_text)["active"])
        self.assertFalse(json.loads(event.new_values_text)["active"])
        self.assertIn("\n", event.old_values_text)

    def test_unscoped_model_events_stay_hidden(self):
        with self.assertLogs("odoo.addons.mtj_prototype.models.audit_history", "WARNING") as logs:
            event = self.Audit._record(self.admin, "Catatan teknis lain")
            self.assertFalse(event.scope)
        self.assertIn("res.users", logs.output[0])
        self.assertEqual(event.res_name, self.admin.display_name)
        for user in self.admin | self.order_reviewer | self.stock_reviewer:
            self.assertFalse(self._visible(user, event))

    def test_open_source_checks_access_to_the_source_record(self):
        event = self.account_events[:1].with_user(self.admin)
        action = event.action_open_source()
        self.assertEqual(action["res_model"], "mtj.account.assignment")
        self.assertEqual(action["res_id"], event.res_id)

        with self.assertRaises(UserError) as missing:
            self.order_event.with_user(self.order_reviewer).action_open_source()
        self.assertNotIsInstance(missing.exception, AccessError)
        with self.assertRaises(AccessError):
            self.order_event.with_user(self.admin).action_open_source()

        mislabeled = self.Audit.sudo().create({
            "res_model": "mtj.account.assignment",
            "res_id": self.env.ref("mtj_prototype.account_technical_admin").id,
            "actor_id": self.admin.id,
            "occurred_at": fields.Datetime.now(),
            "action": "Catatan uji akses sumber",
            "scope": "order",
        })
        with self.assertRaises(AccessError):
            mislabeled.with_user(self.order_reviewer).action_open_source()

    def test_audited_mtj_models_declare_a_valid_scope(self):
        registry = self.env.registry
        declared = {
            name for name in registry
            if name.startswith("mtj.") and hasattr(registry[name], "_mtj_audit_scope")
        }
        recorded = {
            name for name in self.Audit.sudo().search([]).mapped("res_model")
            if name.startswith("mtj.") and name in registry
        }
        self.assertLessEqual(REQUIRED_SCOPED_MODELS, declared | recorded)
        for name in sorted(REQUIRED_SCOPED_MODELS | declared | recorded):
            with self.subTest(model=name):
                scope = getattr(registry[name], "_mtj_audit_scope", None)
                self.assertIn(
                    scope, VALID_SCOPES,
                    f"{name} mencatat riwayat tetapi _mtj_audit_scope bernilai {scope!r}",
                )
