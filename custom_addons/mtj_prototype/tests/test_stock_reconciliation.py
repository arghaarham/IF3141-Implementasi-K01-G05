from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase


class TestStockReconciliation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator = cls.env.ref("mtj_prototype.account_stock_operator").user_id
        cls.stock_reviewer = cls.env.ref("mtj_prototype.account_reviewer_stock").user_id
        cls.order_reviewer = cls.env.ref("mtj_prototype.account_reviewer_order").user_id
        cls.admin = cls.env.ref("mtj_prototype.account_technical_admin").user_id

        cls.product_wb = cls.env.ref("mtj_prototype.product_wb_01")
        cls.product_bk = cls.env.ref("mtj_prototype.product_bk_01")
        cls.product_zp = cls.env.ref("mtj_prototype.product_zp_01")
        cls.product_neg = cls.env.ref("mtj_prototype.product_neg_01")
        cls.mapping_zp = cls.env.ref("mtj_prototype.mapping_zp_01_pack")

        cls.sessions = cls.env["mtj.stock.session"].with_user(cls.operator)
        cls.audit = cls.env["mtj.audit.event"].with_user(cls.stock_reviewer)

    def _create_base_session(self, name, *, lines_a=None, lines_b=None, meta_b_overrides=None):
        ref_time = "2026-11-08 03:00:00"
        if lines_a is None:
            lines_a = [
                {"raw_sku": "WB-01", "raw_product_name": "Webbing Uji", "raw_qty": 10, "raw_uom": "roll", "product_id": self.product_wb.id},
                {"raw_sku": "BK-01", "raw_product_name": "Buckle Uji", "raw_qty": 50, "raw_uom": "pcs", "product_id": self.product_bk.id},
                {"raw_sku": "NEG-01", "raw_product_name": "Kancing Uji Negatif", "raw_qty": 4, "raw_uom": "pcs", "product_id": self.product_neg.id},
                {"raw_sku": "ZP-01", "raw_product_name": "Zipper Uji", "raw_qty": 30, "raw_uom": "pcs", "product_id": self.product_zp.id},
            ]
        if lines_b is None:
            lines_b = [
                {"raw_sku": "WB-01", "raw_product_name": "Webbing Uji", "raw_qty": 8, "raw_uom": "roll", "product_id": self.product_wb.id},
                {"raw_sku": "BK-01", "raw_product_name": "Buckle Uji", "raw_qty": 50, "raw_uom": "pcs", "product_id": self.product_bk.id},
                {"raw_sku": "NEG-01", "raw_product_name": "Kancing Uji Negatif", "raw_qty": 7, "raw_uom": "pcs", "product_id": self.product_neg.id},
                {"raw_sku": "ZP-01", "raw_product_name": "Zipper Uji", "raw_qty": 3, "raw_uom": "pack", "product_id": self.product_zp.id},
            ]
        meta_b = {
            "side": "b",
            "source_name": "Marketplace sintetis",
            "source_type": "marketplace",
            "reference_time": ref_time,
            "timezone": "WIB",
            "scope": "Gudang A (uji)",
            "quantity_type": "Tersedia (uji)",
            "line_ids": [Command.create(line) for line in lines_b],
        }
        if meta_b_overrides:
            meta_b.update(meta_b_overrides)

        return self.sessions.create({
            "name": name,
            "dataset_ids": [
                Command.create({
                    "side": "a",
                    "source_name": "Ketoko sintetis",
                    "source_type": "ketoko",
                    "reference_time": ref_time,
                    "timezone": "WIB",
                    "scope": "Gudang A (uji)",
                    "quantity_type": "Tersedia (uji)",
                    "line_ids": [Command.create(line) for line in lines_a],
                }),
                Command.create(meta_b),
            ],
        })

    def test_demo_session_and_correction_flow(self):
        demo_session = self.env.ref("mtj_prototype.stock_session_uji_001").with_user(self.operator)
        self.assertEqual(demo_session.state, "compared")
        self.assertEqual(len(demo_session.dataset_ids), 2)
        self.assertEqual(len(demo_session.result_ids), 4)

        by_sku = {res.sku_display: res for res in demo_session.result_ids}
        self.assertEqual(by_sku["WB-01"].category, "discrepancy")
        self.assertTrue(by_sku["WB-01"].has_diff)
        self.assertEqual(by_sku["WB-01"].diff_display, "+2")
        self.assertEqual(by_sku["WB-01"].followup_id.state, "checked")
        self.assertEqual(by_sku["WB-01"].followup_id.reference_code, "STK-UJI-01")

        self.assertEqual(by_sku["BK-01"].category, "match")
        self.assertEqual(by_sku["BK-01"].diff_display, "0")

        self.assertEqual(by_sku["NEG-01"].category, "discrepancy")
        self.assertEqual(by_sku["NEG-01"].diff_display, "-3")
        self.assertEqual(by_sku["NEG-01"].followup_id.state, "open")

        self.assertFalse(by_sku["ZP-01"].is_comparable)
        self.assertEqual(by_sku["ZP-01"].category, "exception")
        self.assertFalse(by_sku["ZP-01"].has_diff)
        self.assertEqual(by_sku["ZP-01"].diff_display, "")

        # Buat sesi koreksi dari SES-UJI-001 dan aktifkan pemetaan 1 pack = 10 pcs
        action = demo_session.action_create_correction_session()
        correction = self.sessions.browse(action["res_id"])
        self.assertEqual(correction.state, "draft")
        self.assertEqual(correction.parent_session_id, demo_session)
        self.assertEqual(len(correction.dataset_ids), 2)

        # Sesi koreksi masih draft tidak boleh dibuatkan sesi koreksi lagi
        with self.assertRaises(UserError):
            correction.action_create_correction_session()

        self.mapping_zp.with_user(self.admin).action_unarchive()
        correction.action_validate_comparability()
        correction.action_compute_discrepancy()
        self.assertEqual(correction.state, "compared")

        corr_by_sku = {res.sku_display: res for res in correction.result_ids}
        self.assertTrue(corr_by_sku["ZP-01"].is_comparable)
        self.assertEqual(corr_by_sku["ZP-01"].category, "match")
        self.assertTrue(corr_by_sku["ZP-01"].has_diff)
        self.assertEqual(corr_by_sku["ZP-01"].qty_a_normalized, 30)
        self.assertEqual(corr_by_sku["ZP-01"].qty_b_normalized, 30)
        self.assertEqual(corr_by_sku["ZP-01"].diff_display, "0")
        self.assertEqual(corr_by_sku["ZP-01"].mapping_b_id, self.mapping_zp)

        # Snapshot sesi asal tetap tidak berubah
        self.assertEqual(by_sku["ZP-01"].category, "exception")

    def test_baseline_idempotency_immutability_and_rbac_followup(self):
        # Draft boleh disimpan walau baru ada 1 dataset
        partial = self.sessions.create({
            "name": "SES-TEST-DRAFT",
            "dataset_ids": [
                Command.create({
                    "side": "a",
                    "source_name": "Ketoko sintetis",
                    "reference_time": "2026-11-08 03:00:00",
                    "timezone": "WIB",
                    "scope": "Gudang A (uji)",
                    "quantity_type": "Tersedia (uji)",
                }),
            ],
        })
        with self.assertRaises(UserError):
            partial.action_validate_comparability()
        with self.assertRaises(UserError):
            partial.action_compute_discrepancy()

        session = self._create_base_session("SES-TEST-001")
        session.action_validate_comparability()
        self.assertEqual(session.state, "validated")

        # Snapshot A/B terkunci setelah divalidasi
        ds_a = session.dataset_ids.filtered(lambda d: d.side == "a")
        with self.assertRaises(ValidationError):
            ds_a.write({"scope": "Gudang B"})
        with self.assertRaises(ValidationError):
            ds_a.line_ids[:1].write({"raw_qty": 99})
        with self.assertRaises(ValidationError):
            ds_a.line_ids[:1].unlink()

        session.action_compute_discrepancy()
        self.assertEqual(session.state, "compared")

        results_before = len(session.result_ids)
        followups_before = self.env["mtj.stock.followup"].search_count([("session_id", "=", session.id)])
        self.assertEqual(results_before, 4)
        self.assertEqual(followups_before, 2)

        # Idempotensi: panggil ulang action_compute_discrepancy pada versi yang sama
        session.action_compute_discrepancy()
        self.assertEqual(len(session.result_ids), results_before)
        self.assertEqual(
            self.env["mtj.stock.followup"].search_count([("session_id", "=", session.id)]),
            followups_before,
        )

        wb_res = session.result_ids.filtered(lambda r: r.sku_display == "WB-01")
        neg_res = session.result_ids.filtered(lambda r: r.sku_display == "NEG-01")
        wb_followup = wb_res.followup_id.with_user(self.operator)
        neg_followup = neg_res.followup_id.with_user(self.operator)
        self.assertEqual(wb_followup.state, "open")

        # Validasi field wajib saat memeriksa temuan
        with self.assertRaises(ValidationError):
            wb_followup.action_mark_checked()

        # Peninjau tidak boleh menutup temuan yang masih Terbuka
        with self.assertRaises(ValidationError):
            wb_followup.with_user(self.stock_reviewer).action_approve_close()

        # Petugas Persediaan mencatat pemeriksaan + STK-UJI-01
        wb_followup.write({
            "pic_id": self.operator.id,
            "examination_result": "Stok fisik 10 roll sesuai Ketoko.",
            "reason": "Sinkronisasi marketplace tertunda.",
            "reference_code": "STK-UJI-01",
        })
        wb_followup.action_mark_checked()
        self.assertEqual(wb_followup.state, "checked")
        self.assertEqual(wb_followup.officer_id, self.operator)
        self.assertTrue(wb_followup.checked_at)

        # Petugas Persediaan tidak boleh menutup temuan
        with self.assertRaises(AccessError):
            wb_followup.action_approve_close()

        # A-05 Lingkup Pesanan harus ditolak saat mencoba menutup temuan stok
        with self.assertRaises(AccessError):
            wb_followup.with_user(self.order_reviewer).action_approve_close()

        # A-06 Administrator Teknis juga tidak boleh melakukan penutupan bisnis persediaan
        with self.assertRaises(AccessError):
            wb_followup.with_user(self.admin).action_approve_close()

        # A-05 Persediaan tidak boleh menutup temuan jika alasan/rujukan tidak lengkap
        neg_followup.write({
            "pic_id": self.operator.id,
            "examination_result": "Selisih minus 3 pcs.",
            "reason": "Selisih stok uji.",
            "reference_code": "STK-NEG-01",
        })
        neg_followup.action_mark_checked()
        neg_followup.sudo().write({"reference_code": ""})
        with self.assertRaises(ValidationError):
            neg_followup.with_user(self.stock_reviewer).action_approve_close()

        # A-05 Persediaan menutup temuan WB-01 dengan data lengkap
        wb_as_reviewer = wb_followup.with_user(self.stock_reviewer)
        wb_as_reviewer.write({"review_note": "Bukti STK-UJI-01 terverifikasi."})
        wb_as_reviewer.action_approve_close()
        self.assertEqual(wb_followup.state, "closed")
        self.assertEqual(wb_followup.reviewer_id, self.stock_reviewer)
        self.assertTrue(wb_followup.closed_at)

        # Jejak audit F-13 tercatat untuk Diperiksa dan Selesai
        events = self.audit.search([
            ("res_model", "=", "mtj.stock.followup"),
            ("res_id", "=", wb_followup.id),
        ], order="id asc")
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].actor_id, self.operator)
        self.assertEqual(events[0].new_values.get("state"), "checked")
        self.assertEqual(events[1].actor_id, self.stock_reviewer)
        self.assertEqual(events[1].new_values.get("state"), "closed")

        # Setelah closed, record bersifat read-only dan snapshot tetap utuh
        with self.assertRaises(ValidationError):
            wb_as_reviewer.write({"review_note": "Ubah ilegal"})
        with self.assertRaises(AccessError):
            wb_as_reviewer.unlink()
        self.assertEqual(ds_a.line_ids.filtered(lambda l: l.raw_sku == "WB-01").raw_qty, 10)

    def test_exception_cases_metadata_missing_duplicate_negative(self):
        # 1. Beda metadata (waktu, cakupan, jenis kuantitas)
        mismatch = self._create_base_session(
            "SES-TEST-META",
            lines_a=[{"raw_sku": "WB-01", "raw_qty": 10, "raw_uom": "roll"}],
            lines_b=[{"raw_sku": "WB-01", "raw_qty": 10, "raw_uom": "roll"}],
            meta_b_overrides={
                "reference_time": "2026-11-08 04:00:00",
                "scope": "Gudang B (uji)",
                "quantity_type": "Fisik (uji)",
            },
        )
        mismatch.action_validate_comparability()
        mismatch.action_compute_discrepancy()
        self.assertTrue(all(not r.is_comparable for r in mismatch.result_ids))
        self.assertTrue(all(r.category == "exception" for r in mismatch.result_ids))
        self.assertTrue(all(not r.has_diff and r.diff_display == "" for r in mismatch.result_ids))

        # 2. Pasangan hilang, duplikat, dan nilai negatif
        edge = self._create_base_session(
            "SES-TEST-EDGE",
            lines_a=[
                {"raw_sku": "WB-01", "raw_qty": 5, "raw_uom": "roll"},
                {"raw_sku": "WB-01", "raw_qty": 6, "raw_uom": "roll"},
                {"raw_sku": "BK-01", "raw_qty": -2, "raw_uom": "pcs"},
                {"raw_sku": "ZP-01", "raw_qty": 10, "raw_uom": "pcs"},
            ],
            lines_b=[
                {"raw_sku": "WB-01", "raw_qty": 5, "raw_uom": "roll"},
                {"raw_sku": "BK-01", "raw_qty": 5, "raw_uom": "pcs"},
            ],
        )
        edge.action_validate_comparability()
        edge.action_compute_discrepancy()
        by_sku = {r.sku_display: r for r in edge.result_ids}
        self.assertEqual(by_sku["WB-01"].category, "exception")
        self.assertIn("duplikat", by_sku["WB-01"].exception_reason.lower())
        self.assertEqual(by_sku["BK-01"].category, "exception")
        self.assertIn("negatif", by_sku["BK-01"].exception_reason.lower())
        self.assertEqual(by_sku["ZP-01"].category, "exception")
        self.assertIn("pasangan", by_sku["ZP-01"].exception_reason.lower())

    def test_stock_menu_visibility(self):
        menu_root = self.env.ref("mtj_prototype.menu_mtj_stock_root").id
        menu_review = self.env.ref("mtj_prototype.menu_mtj_stock_review").id

        op_menus = self.env["ir.ui.menu"].with_user(self.operator)._visible_menu_ids()
        rev_menus = self.env["ir.ui.menu"].with_user(self.stock_reviewer)._visible_menu_ids()
        ord_menus = self.env["ir.ui.menu"].with_user(self.order_reviewer)._visible_menu_ids()

        self.assertIn(menu_root, op_menus)
        self.assertNotIn(menu_review, op_menus)
        self.assertIn(menu_root, rev_menus)
        self.assertIn(menu_review, rev_menus)
        self.assertNotIn(menu_root, ord_menus)
