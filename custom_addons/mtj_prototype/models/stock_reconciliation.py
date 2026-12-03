from math import isfinite

from odoo import _, Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_is_zero


def _normalize_code(value):
    return (value or "").strip().upper()


class StockSession(models.Model):
    _name = "mtj.stock.session"
    _mtj_audit_scope = "stock"
    _description = "Sesi Rekonsiliasi Persediaan"
    _order = "id desc"

    name = fields.Char(string="Nomor Sesi", required=True, copy=False)
    state = fields.Selection(
        [
            ("draft", "Draf"),
            ("validated", "Tervalidasi"),
            ("compared", "Selesai Dibandingkan"),
        ],
        string="Status",
        required=True,
        default="draft",
        copy=False,
    )
    version = fields.Integer(string="Versi", required=True, default=1, copy=False)
    executor_id = fields.Many2one(
        "res.users",
        string="Pelaksana",
        required=True,
        default=lambda self: self.env.user,
        ondelete="restrict",
    )
    parent_session_id = fields.Many2one(
        "mtj.stock.session",
        string="Sesi Asal (Koreksi)",
        readonly=True,
        ondelete="restrict",
        copy=False,
    )
    correction_session_ids = fields.One2many(
        "mtj.stock.session",
        "parent_session_id",
        string="Sesi Koreksi",
    )
    dataset_ids = fields.One2many(
        "mtj.stock.dataset",
        "session_id",
        string="Dataset Sumber",
    )
    result_ids = fields.One2many(
        "mtj.stock.result",
        "session_id",
        string="Hasil Rekonsiliasi",
    )

    _sql_constraints = [
        ("name_unique", "UNIQUE(name)", "Nomor sesi sudah digunakan."),
    ]

    @api.constrains("dataset_ids")
    def _check_dataset_limit(self):
        for session in self:
            if len(session.dataset_ids) > 2:
                raise ValidationError(
                    _("Satu sesi rekonsiliasi maksimal memiliki 2 dataset (Sumber A dan Sumber B).")
                )

    def write(self, vals):
        if not self.env.context.get("_allow_stock_transition") and not self.env.is_superuser():
            if {"state", "version"} & vals.keys():
                raise AccessError(
                    _("Status dan versi sesi hanya dapat diubah melalui alur kerja rekonsiliasi.")
                )
            for session in self:
                if session.state != "draft":
                    raise ValidationError(
                        _("Sesi yang sudah diproses tidak dapat diubah. Buat sesi koreksi untuk memperbaiki data.")
                    )
        return super().write(vals)

    def unlink(self):
        for session in self:
            if session.state != "draft" and not self.env.is_superuser():
                raise ValidationError(_("Sesi yang sudah diproses tidak dapat dihapus."))
        return super().unlink()

    def _check_stock_operator(self):
        if not self.env.is_superuser() and not self.env.user.has_group(
            "mtj_prototype.group_mtj_stock_operator"
        ):
            raise AccessError(
                _("Hanya Petugas Persediaan yang berwenang memproses sesi rekonsiliasi stok.")
            )

    def _action_open_results(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "mtj_prototype.action_mtj_stock_result"
        )
        action["domain"] = [
            ("session_id", "=", self.id),
            ("session_version", "=", self.version),
        ]
        action["context"] = {"default_session_id": self.id}
        return action

    def action_open_results(self):
        return self._action_open_results()

    def action_create_correction_session(self):
        self.ensure_one()
        self._check_stock_operator()
        self.check_access_rights("read")
        self.check_access_rule("read")
        self.check_access_rights("create")
        if self.state == "draft":
            raise UserError(
                _("Sesi koreksi hanya dapat dibuat dari sesi yang sudah divalidasi atau dibandingkan.")
            )

        seq = 1
        while True:
            candidate_name = f"{self.name}-KOR-{seq}"
            if not self.sudo().search_count([("name", "=", candidate_name)]):
                break
            seq += 1

        dataset_commands = []
        for dataset in self.dataset_ids.sorted(key=lambda d: d.side):
            line_commands = [
                Command.create({
                    "raw_sku": line.raw_sku,
                    "raw_product_name": line.raw_product_name,
                    "raw_qty": line.raw_qty,
                    "raw_uom": line.raw_uom,
                    "product_id": line.product_id.id,
                })
                for line in dataset.line_ids.sorted(key=lambda l: l.id)
            ]
            dataset_commands.append(
                Command.create({
                    "side": dataset.side,
                    "source_name": dataset.source_name,
                    "source_type": dataset.source_type,
                    "reference_time": dataset.reference_time,
                    "timezone": dataset.timezone,
                    "scope": dataset.scope,
                    "quantity_type": dataset.quantity_type,
                    "line_ids": line_commands,
                })
            )

        correction = self.create({
            "name": candidate_name,
            "state": "draft",
            "version": 1,
            "executor_id": self.env.user.id,
            "parent_session_id": self.id,
            "dataset_ids": dataset_commands,
        })
        return {
            "type": "ir.actions.act_window",
            "name": _("Sesi Koreksi"),
            "res_model": "mtj.stock.session",
            "res_id": correction.id,
            "view_mode": "form",
            "target": "current",
        }

    def _validate_prerequisites(self):
        self.ensure_one()
        ds_a = self.dataset_ids.filtered(lambda d: d.side == "a")
        ds_b = self.dataset_ids.filtered(lambda d: d.side == "b")
        if len(ds_a) != 1 or len(ds_b) != 1:
            raise UserError(
                _("Sesi harus memiliki tepat satu Dataset Sumber A dan satu Dataset Sumber B.")
            )
        for ds in (ds_a, ds_b):
            if (
                not (ds.source_name or "").strip()
                or not ds.reference_time
                or not (ds.timezone or "").strip()
                or not (ds.scope or "").strip()
                or not (ds.quantity_type or "").strip()
            ):
                raise UserError(
                    _("Metadata Dataset A dan B wajib diisi lengkap (nama sumber, waktu acuan, zona waktu, cakupan, dan jenis kuantitas).")
                )
            if not ds.line_ids:
                raise UserError(
                    _("Dataset Sumber A dan Sumber B masing-masing harus memiliki minimal satu baris stok.")
                )
        return ds_a, ds_b

    @staticmethod
    def _compare_dataset_metadata(ds_a, ds_b):
        diffs = []
        if ds_a.reference_time != ds_b.reference_time:
            diffs.append("waktu acuan")
        if (ds_a.timezone or "").strip().lower() != (ds_b.timezone or "").strip().lower():
            diffs.append("zona waktu")
        if (ds_a.scope or "").strip() != (ds_b.scope or "").strip():
            diffs.append("cakupan gudang/lokasi")
        if (ds_a.quantity_type or "").strip() != (ds_b.quantity_type or "").strip():
            diffs.append("jenis kuantitas")
        return diffs

    def _resolve_line_product(self, line, source_type, uom_by_name):
        """Resolve active product and pairing key for a raw stock line."""
        norm_sku = _normalize_code(line.raw_sku)
        product = self.env["mtj.product"]
        product_inactive = False
        if line.product_id:
            if line.product_id.active:
                product = line.product_id
            else:
                product_inactive = True
        if not product and not product_inactive and norm_sku:
            product = self.env["mtj.product"].search(
                [("sku", "=", norm_sku), ("active", "=", True)], limit=1
            )
            if not product:
                inactive_prod = (
                    self.env["mtj.product"]
                    .with_context(active_test=False)
                    .search([("sku", "=", norm_sku), ("active", "=", False)], limit=1)
                )
                if inactive_prod:
                    product_inactive = True
        if not product and not product_inactive and norm_sku:
            uom_key = (line.raw_uom or "").strip().lower()
            source_uom = uom_by_name.get(uom_key)
            if source_uom:
                mapping = self.env["mtj.uom.mapping"]._find_approved(
                    source_type, norm_sku, source_uom
                )
                if mapping and mapping.product_id.active:
                    product = mapping.product_id
        key = ("product", product.id) if product else ("sku", norm_sku)
        sku_display = product.sku if product else (norm_sku or line.raw_sku or "")
        return key, product, product_inactive, sku_display

    def _normalize_side_line(self, line, product, source_type, uom_by_name):
        """Normalize a single line quantity to the product reference UOM."""
        ref_uom = product.uom_id
        raw_uom_clean = (line.raw_uom or "").strip().lower()
        ref_uom_clean = (ref_uom.name or "").strip().lower()
        if raw_uom_clean == ref_uom_clean:
            return line.raw_qty, self.env["mtj.uom.mapping"], 1.0, None
        source_uom = uom_by_name.get(raw_uom_clean)
        if not source_uom:
            return 0.0, self.env["mtj.uom.mapping"], 0.0, _(
                "Satuan belum memiliki pemetaan aktif yang disetujui."
            )
        mapping = self.env["mtj.uom.mapping"]._find_approved(
            source_type, line.raw_sku, source_uom
        )
        if (
            not mapping
            or not (mapping.approval_basis or "").strip()
            or not isfinite(mapping.factor)
            or mapping.factor <= 0
        ):
            return 0.0, self.env["mtj.uom.mapping"], 0.0, _(
                "Satuan belum memiliki pemetaan aktif yang disetujui."
            )
        return line.raw_qty * mapping.factor, mapping, mapping.factor, None

    def action_validate_comparability(self):
        self.ensure_one()
        self._check_stock_operator()
        self.check_access_rights("write")
        self.check_access_rule("write")
        if self.state == "compared":
            raise UserError(
                _("Sesi sudah selesai dibandingkan. Buat sesi koreksi untuk memproses ulang data.")
            )

        ds_a, ds_b = self._validate_prerequisites()
        meta_diffs = self._compare_dataset_metadata(ds_a, ds_b)
        active_uoms = self.env["uom.uom"].search([("active", "=", True)])
        uom_by_name = {(uom.name or "").strip().lower(): uom for uom in active_uoms}

        source_a = ds_a._resolved_source_type()
        source_b = ds_b._resolved_source_type()

        ordered_keys = []
        grouped = {}
        for side, dataset, source_type in (("a", ds_a, source_a), ("b", ds_b, source_b)):
            for line in dataset.line_ids.sorted(key=lambda l: l.id):
                key, product, product_inactive, sku_display = self._resolve_line_product(
                    line, source_type, uom_by_name
                )
                if key not in grouped:
                    ordered_keys.append(key)
                    grouped[key] = {
                        "a": [],
                        "b": [],
                        "product": product,
                        "product_inactive": product_inactive,
                        "sku_display": sku_display,
                    }
                else:
                    if product and not grouped[key]["product"]:
                        grouped[key]["product"] = product
                        grouped[key]["sku_display"] = product.sku
                    grouped[key]["product_inactive"] = (
                        grouped[key]["product_inactive"] or product_inactive
                    )
                grouped[key][side].append(line)

        existing_uncompared = self.result_ids.filtered(
            lambda r: r.session_version == self.version and not r.followup_ids
        )
        if existing_uncompared:
            existing_uncompared.sudo().unlink()

        result_vals = []
        for key in ordered_keys:
            entry = grouped[key]
            a_lines = entry["a"]
            b_lines = entry["b"]
            product = entry["product"]
            reasons = []

            if meta_diffs:
                reasons.append(
                    _("Ketidaksesuaian metadata antar dataset (%s).") % ", ".join(meta_diffs)
                )
            if len(a_lines) > 1 or len(b_lines) > 1:
                reasons.append(_("Data duplikat pada dataset sumber."))
            if not a_lines or not b_lines:
                reasons.append(_("Pasangan data tidak ditemukan di sisi pembanding."))
            if any(not isfinite(line.raw_qty) or line.raw_qty < 0 for line in a_lines + b_lines):
                reasons.append(_("Nilai kuantitas negatif tidak valid."))

            if entry["product_inactive"] or not product:
                reasons.append(_("Produk tidak ditemukan atau tidak aktif di katalog acuan."))

            qty_a_norm = 0.0
            qty_b_norm = 0.0
            mapping_a = self.env["mtj.uom.mapping"]
            mapping_b = self.env["mtj.uom.mapping"]
            factor_a = 0.0
            factor_b = 0.0

            if product and not entry["product_inactive"]:
                if len(a_lines) == 1 and isfinite(a_lines[0].raw_qty) and a_lines[0].raw_qty >= 0:
                    qty_a_norm, mapping_a, factor_a, err_a = self._normalize_side_line(
                        a_lines[0], product, source_a, uom_by_name
                    )
                    if err_a and err_a not in reasons:
                        reasons.append(err_a)
                if len(b_lines) == 1 and isfinite(b_lines[0].raw_qty) and b_lines[0].raw_qty >= 0:
                    qty_b_norm, mapping_b, factor_b, err_b = self._normalize_side_line(
                        b_lines[0], product, source_b, uom_by_name
                    )
                    if err_b and err_b not in reasons:
                        reasons.append(err_b)

            is_comparable = not reasons
            result_vals.append({
                "session_id": self.id,
                "session_version": self.version,
                "product_id": product.id if product else False,
                "sku_display": entry["sku_display"],
                "line_a_id": a_lines[0].id if a_lines else False,
                "line_b_id": b_lines[0].id if b_lines else False,
                "mapping_a_id": mapping_a.id if mapping_a else False,
                "mapping_b_id": mapping_b.id if mapping_b else False,
                "factor_a": factor_a,
                "factor_b": factor_b,
                "qty_a_normalized": qty_a_norm if is_comparable or factor_a > 0 else 0.0,
                "qty_b_normalized": qty_b_norm if is_comparable or factor_b > 0 else 0.0,
                "uom_ref_id": product.uom_id.id if product else False,
                "is_comparable": is_comparable,
                "category": False if is_comparable else "exception",
                "has_diff": False,
                "diff_qty": 0.0,
                "exception_reason": " ".join(reasons) if reasons else False,
            })

        self.env["mtj.stock.result"].sudo().create(result_vals)
        self.sudo().with_context(_allow_stock_transition=True).write({"state": "validated"})
        return True

    def action_compute_discrepancy(self):
        self.ensure_one()
        self._check_stock_operator()
        self.check_access_rights("write")
        self.check_access_rule("write")
        if self.state == "draft":
            raise UserError(
                _("Jalankan pemeriksaan kesebandingan terlebih dahulu sebelum menghitung selisih.")
            )

        current_results = self.result_ids.filtered(
            lambda r: r.session_version == self.version
        )
        if self.state == "compared" and current_results:
            return self._action_open_results()
        if not current_results:
            raise UserError(_("Hasil pemeriksaan kesebandingan untuk versi sesi ini tidak ditemukan."))

        followup_model = self.env["mtj.stock.followup"].sudo()
        for res in current_results:
            if res.is_comparable:
                diff = res.qty_a_normalized - res.qty_b_normalized
                rounding = res.uom_ref_id.rounding or 0.01
                is_zero = float_is_zero(diff, precision_rounding=rounding)
                category = "match" if is_zero else "discrepancy"
                res.sudo().write({
                    "diff_qty": 0.0 if is_zero else diff,
                    "has_diff": True,
                    "category": category,
                })
                if category == "discrepancy" and not res.followup_ids:
                    followup_model.create({"result_id": res.id, "state": "open"})
            else:
                res.sudo().write({
                    "category": "exception",
                    "has_diff": False,
                    "diff_qty": 0.0,
                })

        self.sudo().with_context(_allow_stock_transition=True).write({"state": "compared"})
        return True

    @api.model
    def _init_demo_session(self):
        """Seed synthetic SES-UJI-001 results and STK-UJI-01 examination idempotently."""
        session = self.env.ref("mtj_prototype.stock_session_uji_001", raise_if_not_found=False)
        operator = self.env.ref("mtj_prototype.account_stock_operator", raise_if_not_found=False)
        if not session or not operator:
            return
        if session.state == "draft":
            session.sudo().with_context(_allow_stock_transition=True).write({
                "executor_id": operator.user_id.id,
            })
            session_as_op = session.with_user(operator.user_id)
            session_as_op.action_validate_comparability()
            session_as_op.action_compute_discrepancy()
        wb_product = self.env.ref("mtj_prototype.product_wb_01", raise_if_not_found=False)
        if wb_product:
            wb_followup = self.env["mtj.stock.followup"].search([
                ("session_id", "=", session.id),
                ("product_id", "=", wb_product.id),
                ("state", "=", "open"),
            ], limit=1)
            if wb_followup:
                wb_followup.with_user(operator.user_id).write({
                    "pic_id": operator.user_id.id,
                    "examination_result": "Pemeriksaan fisik Gudang A menunjukkan stok aktual 10 roll, marketplace belum tersinkronisasi 2 roll.",
                    "reason": "Keterlambatan pembaruan stok pada kanal marketplace sintetis.",
                    "reference_code": "STK-UJI-01",
                })
                wb_followup.with_user(operator.user_id).action_mark_checked()


class StockDataset(models.Model):
    _name = "mtj.stock.dataset"
    _description = "Dataset Stok"
    _order = "session_id, side, id"

    session_id = fields.Many2one(
        "mtj.stock.session",
        string="Sesi",
        required=True,
        ondelete="cascade",
    )
    side = fields.Selection(
        [("a", "Sumber A"), ("b", "Sumber B")],
        string="Sisi Sumber",
        required=True,
    )
    source_name = fields.Char(string="Nama Sumber", required=True)
    source_type = fields.Selection(
        [("ketoko", "Ketoko (Uji)"), ("marketplace", "Marketplace (Uji)")],
        string="Jenis Sumber",
    )
    reference_time = fields.Datetime(string="Waktu Acuan", required=True)
    timezone = fields.Char(string="Zona Waktu", required=True, default="Asia/Jakarta")
    scope = fields.Char(string="Cakupan Gudang/Lokasi", required=True)
    quantity_type = fields.Char(string="Jenis Kuantitas", required=True)
    line_ids = fields.One2many("mtj.stock.line", "dataset_id", string="Baris Stok")

    _sql_constraints = [
        (
            "session_side_unique",
            "UNIQUE(session_id, side)",
            "Setiap sesi hanya boleh memiliki satu dataset Sumber A dan satu dataset Sumber B.",
        ),
    ]

    def _resolved_source_type(self):
        self.ensure_one()
        if self.source_type:
            return self.source_type
        lower_name = (self.source_name or "").strip().lower()
        if "ketoko" in lower_name:
            return "ketoko"
        if "marketplace" in lower_name:
            return "marketplace"
        return "ketoko" if self.side == "a" else "marketplace"

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            session_ids = {vals.get("session_id") for vals in vals_list if vals.get("session_id")}
            if session_ids:
                sessions = self.env["mtj.stock.session"].browse(list(session_ids))
                if any(session.state != "draft" for session in sessions):
                    raise ValidationError(
                        _("Dataset tidak dapat ditambahkan ke sesi yang sudah diproses.")
                    )
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.is_superuser():
            if any(dataset.session_id.state != "draft" for dataset in self):
                raise ValidationError(
                    _("Dataset tidak dapat diubah karena sesi sudah diproses (snapshot terkunci).")
                )
            if "session_id" in vals:
                target_session = self.env["mtj.stock.session"].browse(vals["session_id"])
                if target_session.state != "draft":
                    raise ValidationError(
                        _("Dataset tidak dapat dipindahkan ke sesi yang sudah diproses.")
                    )
        return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser():
            if any(dataset.session_id.state != "draft" for dataset in self):
                raise ValidationError(
                    _("Dataset tidak dapat dihapus karena sesi sudah diproses (snapshot terkunci).")
                )
        return super().unlink()


class StockLine(models.Model):
    _name = "mtj.stock.line"
    _description = "Baris Stok Mentah"
    _order = "dataset_id, id"

    dataset_id = fields.Many2one(
        "mtj.stock.dataset",
        string="Dataset",
        required=True,
        ondelete="cascade",
    )
    session_id = fields.Many2one(
        "mtj.stock.session",
        string="Sesi",
        related="dataset_id.session_id",
        store=True,
    )
    raw_sku = fields.Char(string="Kode/SKU Sumber", required=True)
    raw_product_name = fields.Char(string="Nama Produk Sumber")
    raw_qty = fields.Float(string="Kuantitas Asli", required=True)
    raw_uom = fields.Char(string="Satuan Asli", required=True)
    product_id = fields.Many2one(
        "mtj.product",
        string="Produk Terpetakan",
        ondelete="restrict",
    )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            dataset_ids = {vals.get("dataset_id") for vals in vals_list if vals.get("dataset_id")}
            if dataset_ids:
                datasets = self.env["mtj.stock.dataset"].browse(list(dataset_ids))
                if any(ds.session_id.state != "draft" for ds in datasets):
                    raise ValidationError(
                        _("Baris stok tidak dapat ditambahkan ke sesi yang sudah diproses.")
                    )
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.is_superuser():
            if any(line.dataset_id.session_id.state != "draft" for line in self):
                raise ValidationError(
                    _("Baris stok tidak dapat diubah karena sesi sudah diproses (snapshot terkunci).")
                )
            if "dataset_id" in vals:
                target_dataset = self.env["mtj.stock.dataset"].browse(vals["dataset_id"])
                if target_dataset.session_id.state != "draft":
                    raise ValidationError(
                        _("Baris stok tidak dapat dipindahkan ke sesi yang sudah diproses.")
                    )
        return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser():
            if any(line.dataset_id.session_id.state != "draft" for line in self):
                raise ValidationError(
                    _("Baris stok tidak dapat dihapus karena sesi sudah diproses (snapshot terkunci).")
                )
        return super().unlink()


class StockResult(models.Model):
    _name = "mtj.stock.result"
    _description = "Hasil Rekonsiliasi Stok"
    _order = "session_id, id"
    _rec_name = "sku_display"

    session_id = fields.Many2one(
        "mtj.stock.session",
        string="Sesi",
        required=True,
        ondelete="cascade",
    )
    session_version = fields.Integer(string="Versi Sesi", required=True, default=1)
    product_id = fields.Many2one(
        "mtj.product",
        string="Produk",
        ondelete="restrict",
    )
    sku_display = fields.Char(string="SKU")
    line_a_id = fields.Many2one(
        "mtj.stock.line",
        string="Baris Sumber A",
        ondelete="set null",
    )
    line_b_id = fields.Many2one(
        "mtj.stock.line",
        string="Baris Sumber B",
        ondelete="set null",
    )
    mapping_a_id = fields.Many2one(
        "mtj.uom.mapping",
        string="Pemetaan A",
        ondelete="restrict",
    )
    mapping_b_id = fields.Many2one(
        "mtj.uom.mapping",
        string="Pemetaan B",
        ondelete="restrict",
    )
    factor_a = fields.Float(string="Faktor Konversi A")
    factor_b = fields.Float(string="Faktor Konversi B")
    qty_a_normalized = fields.Float(string="Nilai A (Acuan)")
    qty_b_normalized = fields.Float(string="Nilai B (Acuan)")
    uom_ref_id = fields.Many2one(
        "uom.uom",
        string="Satuan Acuan",
        ondelete="restrict",
    )
    is_comparable = fields.Boolean(string="Sebanding", default=False)
    category = fields.Selection(
        [
            ("match", "Sesuai"),
            ("discrepancy", "Berselisih"),
            ("exception", "Pengecualian"),
        ],
        string="Kategori",
    )
    has_diff = fields.Boolean(string="Selisih Dihitung", default=False)
    diff_qty = fields.Float(string="Selisih (A - B)")
    diff_display = fields.Char(
        string="Selisih",
        compute="_compute_diff_display",
        store=True,
    )
    exception_reason = fields.Text(string="Alasan Pengecualian")
    followup_ids = fields.One2many(
        "mtj.stock.followup",
        "result_id",
        string="Tindak Lanjut",
    )
    followup_id = fields.Many2one(
        "mtj.stock.followup",
        string="Temuan",
        compute="_compute_followup_id",
    )

    @api.depends("has_diff", "diff_qty", "uom_ref_id.rounding")
    def _compute_diff_display(self):
        for res in self:
            if not res.has_diff:
                res.diff_display = ""
                continue
            rounding = res.uom_ref_id.rounding or 0.01
            if float_is_zero(res.diff_qty, precision_rounding=rounding):
                res.diff_display = "0"
            elif abs(res.diff_qty - round(res.diff_qty)) < 1e-6:
                res.diff_display = f"{int(round(res.diff_qty)):+d}"
            else:
                res.diff_display = f"{res.diff_qty:+g}"

    @api.depends("followup_ids")
    def _compute_followup_id(self):
        for res in self:
            res.followup_id = res.followup_ids[:1]

    def action_open_followup(self):
        self.ensure_one()
        followup = self.followup_ids[:1]
        if not followup:
            raise UserError(_("Tidak ada tindak lanjut temuan untuk baris hasil ini."))
        return {
            "type": "ir.actions.act_window",
            "name": _("Detail Temuan Stok"),
            "res_model": "mtj.stock.followup",
            "res_id": followup.id,
            "view_mode": "form",
            "target": "current",
        }


class StockFollowup(models.Model):
    _name = "mtj.stock.followup"
    _description = "Tindak Lanjut Temuan Stok"
    _mtj_audit_scope = "stock"
    _order = "id desc"

    result_id = fields.Many2one(
        "mtj.stock.result",
        string="Hasil Stok",
        required=True,
        ondelete="restrict",
    )
    session_id = fields.Many2one(
        "mtj.stock.session",
        string="Sesi",
        related="result_id.session_id",
        store=True,
    )
    product_id = fields.Many2one(
        "mtj.product",
        string="Produk",
        related="result_id.product_id",
        store=True,
    )
    sku_display = fields.Char(
        string="SKU",
        related="result_id.sku_display",
        store=True,
    )
    uom_ref_id = fields.Many2one(
        "uom.uom",
        string="Satuan Acuan",
        related="result_id.uom_ref_id",
    )
    qty_a_normalized = fields.Float(
        string="Nilai A (Acuan)",
        related="result_id.qty_a_normalized",
    )
    qty_b_normalized = fields.Float(
        string="Nilai B (Acuan)",
        related="result_id.qty_b_normalized",
    )
    diff_display = fields.Char(
        string="Selisih",
        related="result_id.diff_display",
    )
    state = fields.Selection(
        [
            ("open", "Terbuka"),
            ("checked", "Diperiksa"),
            ("closed", "Selesai"),
        ],
        string="Status",
        required=True,
        default="open",
    )
    pic_id = fields.Many2one(
        "res.users",
        string="Penanggung Jawab",
        ondelete="restrict",
    )
    officer_id = fields.Many2one(
        "res.users",
        string="Petugas Pemeriksa",
        readonly=True,
        ondelete="restrict",
    )
    checked_at = fields.Datetime(string="Waktu Pemeriksaan", readonly=True)
    examination_result = fields.Text(string="Hasil Pemeriksaan")
    reason = fields.Text(string="Alasan")
    reference_code = fields.Char(string="Kode Rujukan Bukti")
    reviewer_id = fields.Many2one(
        "res.users",
        string="Peninjau Penutup",
        readonly=True,
        ondelete="restrict",
    )
    closed_at = fields.Datetime(string="Waktu Penutupan", readonly=True)
    review_note = fields.Text(string="Catatan Peninjau")

    _sql_constraints = [
        (
            "result_unique",
            "UNIQUE(result_id)",
            "Setiap hasil berselisih hanya boleh memiliki satu catatan tindak lanjut.",
        ),
    ]

    @api.depends("session_id.name", "sku_display", "reference_code")
    def _compute_display_name(self):
        for rec in self:
            prefix = rec.reference_code or rec.session_id.name or _("Temuan")
            sku = rec.sku_display or ""
            rec.display_name = f"[{prefix}] {sku}".strip()

    def write(self, vals):
        if not self.env.context.get("_allow_followup_transition") and not self.env.is_superuser():
            protected = {"state", "officer_id", "checked_at", "reviewer_id", "closed_at", "result_id"}
            if protected & vals.keys():
                raise AccessError(
                    _("Status dan jejak audit temuan hanya dapat diubah melalui tombol aksi resmi.")
                )
            operator_fields = {"pic_id", "examination_result", "reason", "reference_code"}
            reviewer_fields = {"review_note"}
            for rec in self:
                if rec.state == "closed":
                    raise ValidationError(
                        _("Temuan yang sudah berstatus Selesai bersifat baca-saja dan tidak dapat diubah.")
                    )
                if operator_fields & vals.keys():
                    if (
                        not self.env.user.has_group("mtj_prototype.group_mtj_stock_operator")
                        and not self.env.user.has_group("base.group_system")
                    ):
                        raise AccessError(
                            _("Hanya Petugas Persediaan yang dapat mengisi data pemeriksaan temuan.")
                        )
                    if rec.state != "open":
                        raise ValidationError(
                            _("Data pemeriksaan hanya dapat diubah saat temuan berstatus Terbuka.")
                        )
                if reviewer_fields & vals.keys():
                    if not self.env.user.has_group("mtj_prototype.group_mtj_reviewer_stock"):
                        raise AccessError(
                            _("Hanya Koordinator/Peninjau Lingkup Persediaan yang dapat mengisi catatan peninjau.")
                        )
                    if rec.state != "checked":
                        raise ValidationError(
                            _("Catatan peninjau hanya dapat diisi saat temuan berstatus Diperiksa.")
                        )
        return super().write(vals)

    def unlink(self):
        raise AccessError(_("Catatan tindak lanjut temuan stok tidak dapat dihapus."))

    def action_mark_checked(self):
        if (
            not self.env.is_superuser()
            and not self.env.user.has_group("mtj_prototype.group_mtj_stock_operator")
            and not self.env.user.has_group("base.group_system")
        ):
            raise AccessError(
                _("Hanya Petugas Persediaan yang berwenang mencatat pemeriksaan temuan stok.")
            )
        self.check_access_rights("write")
        self.check_access_rule("read")

        audit_model = self.env["mtj.audit.event"]
        for rec in self:
            if rec.state != "open":
                raise ValidationError(
                    _("Pemeriksaan hanya dapat dicatat pada temuan berstatus Terbuka.")
                )
        self.check_access_rule("write")

        for rec in self:
            if (
                not rec.pic_id
                or not (rec.examination_result or "").strip()
                or not (rec.reason or "").strip()
                or not (rec.reference_code or "").strip()
            ):
                raise ValidationError(
                    _("Penanggung jawab, hasil pemeriksaan, alasan, dan kode rujukan bukti wajib diisi.")
                )
            before = {
                "state": rec.state,
                "pic_id": rec.pic_id.id or False,
                "reference_code": rec.reference_code or "",
            }
            rec.sudo().with_context(_allow_followup_transition=True).write({
                "state": "checked",
                "officer_id": self.env.user.id,
                "checked_at": fields.Datetime.now(),
            })
            after = {
                "state": rec.state,
                "officer_id": rec.officer_id.id,
                "pic_id": rec.pic_id.id,
                "reference_code": rec.reference_code,
            }
            audit_model._record(
                rec,
                "Catat pemeriksaan temuan stok",
                old_values=before,
                new_values=after,
                reason=rec.reason,
            )
        return True

    def action_approve_close(self):
        if not self.env.is_superuser() and not self.env.user.has_group(
            "mtj_prototype.group_mtj_reviewer_stock"
        ):
            raise AccessError(
                _("Hanya Koordinator/Peninjau Lingkup Persediaan yang berwenang menyetujui penutupan temuan stok.")
            )
        self.check_access_rights("write")
        self.check_access_rule("read")

        audit_model = self.env["mtj.audit.event"]
        for rec in self:
            if rec.state != "checked":
                raise ValidationError(
                    _("Penutupan hanya dapat disetujui untuk temuan yang berstatus Diperiksa.")
                )
        self.check_access_rule("write")

        for rec in self:
            if not (rec.reason or "").strip() or not (rec.reference_code or "").strip():
                raise ValidationError(
                    _("Alasan dan kode rujukan bukti harus lengkap sebelum penutupan temuan disetujui.")
                )
            before = {
                "state": rec.state,
                "reason": rec.reason or "",
                "reference_code": rec.reference_code or "",
            }
            rec.sudo().with_context(_allow_followup_transition=True).write({
                "state": "closed",
                "reviewer_id": self.env.user.id,
                "closed_at": fields.Datetime.now(),
            })
            after = {
                "state": rec.state,
                "reviewer_id": rec.reviewer_id.id,
                "review_note": rec.review_note or "",
                "reference_code": rec.reference_code,
            }
            audit_model._record(
                rec,
                "Setujui penutupan temuan stok",
                old_values=before,
                new_values=after,
                reason=rec.review_note or rec.reason,
            )
        return True

    def action_view_audit(self):
        self.ensure_one()
        if not self.env.is_superuser() and not self.env.user.has_group(
            "mtj_prototype.group_mtj_reviewer_stock"
        ):
            raise AccessError(
                _("Riwayat temuan stok hanya dapat dibuka oleh Koordinator/Peninjau Lingkup Persediaan.")
            )
        self.check_access_rights("read")
        self.check_access_rule("read")
        action = self.env["ir.actions.actions"]._for_xml_id(
            "mtj_prototype.action_mtj_stock_audit"
        )
        action["domain"] = [("res_model", "=", self._name), ("res_id", "=", self.id)]
        return action
