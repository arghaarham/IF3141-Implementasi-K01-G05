from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


def _normalize_code(value):
    return (value or "").strip().upper()


class Product(models.Model):
    _name = "mtj.product"
    _description = "Produk Uji"
    _order = "sku"
    _rec_names_search = ["sku", "name", "variant"]

    sku = fields.Char(string="SKU", required=True)
    name = fields.Char(string="Nama Produk", required=True)
    variant = fields.Char(string="Varian")
    uom_id = fields.Many2one(
        "uom.uom", string="Satuan Acuan", required=True, ondelete="restrict"
    )
    sample_price = fields.Float(string="Harga Contoh (Rp)", required=True, default=0)
    active = fields.Boolean(string="Aktif", default=True)

    _sql_constraints = [
        ("sku_unique", "UNIQUE(sku)", "SKU produk sudah digunakan."),
    ]

    @api.depends("sku", "name")
    def _compute_display_name(self):
        for product in self:
            product.display_name = product.name

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([
            dict(values, sku=_normalize_code(values.get("sku"))) for values in vals_list
        ])

    def write(self, values):
        if "sku" in values:
            values = dict(values, sku=_normalize_code(values["sku"]))
        return super().write(values)

    @api.constrains("sku", "name", "uom_id", "sample_price")
    def _check_catalog_values(self):
        for product in self:
            if not product.sku or not product.name.strip():
                raise ValidationError(_("SKU dan nama produk wajib diisi."))
            if not product.uom_id.exists() or not product.uom_id.active:
                raise ValidationError(_("Satuan acuan harus menggunakan satuan Odoo yang aktif."))
            if not isfinite(product.sample_price) or product.sample_price < 0:
                raise ValidationError(_("Harga contoh harus berupa angka nonnegatif."))

    @api.constrains("uom_id")
    def _check_mapping_reference_unit(self):
        for product in self:
            if self.env["mtj.uom.mapping"].with_context(active_test=True).search_count([
                ("product_id", "=", product.id),
                ("active", "=", True),
                ("reference_uom_id", "!=", product.uom_id.id),
            ]):
                raise ValidationError(_("Arsipkan pemetaan aktif sebelum mengganti satuan acuan."))

    def _check_available_for_new_transaction(self):
        """Validate a newly selected product on the caller's transaction."""
        self.check_access_rights("read")
        self.check_access_rule("read")
        if self.exists() != self or any(not product.active for product in self):
            raise ValidationError(_("Pilih produk yang masih aktif untuk transaksi baru."))


class UomMapping(models.Model):
    _name = "mtj.uom.mapping"
    _description = "Pemetaan Satuan Uji"
    _order = "source, source_code, id"
    _rec_name = "source_code"

    source = fields.Selection(
        [("ketoko", "Ketoko (Uji)"), ("marketplace", "Marketplace (Uji)")],
        string="Sumber",
        required=True,
    )
    source_code = fields.Char(string="Kode Produk Sumber", required=True)
    source_uom_id = fields.Many2one(
        "uom.uom", string="Satuan Sumber", required=True, ondelete="restrict"
    )
    product_id = fields.Many2one(
        "mtj.product", string="Produk Acuan", required=True, ondelete="restrict", index=True
    )
    reference_uom_id = fields.Many2one(
        "uom.uom", string="Satuan Acuan", required=True, ondelete="restrict"
    )
    factor = fields.Float(string="Faktor Konversi", required=True, default=1)
    approval_basis = fields.Text(string="Dasar Persetujuan", required=True)
    active = fields.Boolean(string="Aktif", default=True)

    def init(self):
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS mtj_uom_mapping_active_source_uniq
            ON mtj_uom_mapping (source, source_code, source_uom_id)
            WHERE active
        """)

    @api.onchange("product_id")
    def _onchange_product_id(self):
        self.reference_uom_id = self.product_id.uom_id

    @api.onchange("source_code")
    def _onchange_source_code(self):
        entered_code = self.source_code
        self.source_code = _normalize_code(entered_code)
        if entered_code and not self.source_code:
            return {"warning": {
                "title": _("Kode produk sumber belum diisi"),
                "message": _("Masukkan kode produk yang digunakan oleh sumber data."),
                "type": "notification",
            }}

    @api.onchange("factor")
    def _onchange_factor(self):
        if not isfinite(self.factor or 0) or self.factor <= 0:
            return {"warning": {
                "title": _("Faktor konversi tidak valid"),
                "message": _("Jumlah satuan acuan harus lebih besar dari nol. Perbaiki nilai sebelum menyimpan."),
                "type": "notification",
            }}

    @api.onchange("approval_basis")
    def _onchange_approval_basis(self):
        if self.approval_basis and not self.approval_basis.strip():
            return {"warning": {
                "title": _("Dasar persetujuan belum diisi"),
                "message": _("Catat alasan atau rujukan persetujuan pemetaan sebelum menyimpan."),
                "type": "notification",
            }}

    @api.onchange("source", "source_code", "source_uom_id", "active")
    def _onchange_active_source_key(self):
        for mapping in self:
            if not mapping.active or not mapping.source or not mapping.source_code or not mapping.source_uom_id:
                continue
            domain = [
                ("source", "=", mapping.source),
                ("source_code", "=", _normalize_code(mapping.source_code)),
                ("source_uom_id", "=", mapping.source_uom_id.id),
                ("active", "=", True),
            ]
            if mapping.id:
                domain.append(("id", "!=", mapping.id))
            if self.search_count(domain):
                return {"warning": {
                    "title": _("Pemetaan aktif sudah tersedia"),
                    "message": _("Sumber, kode produk, dan satuan ini sudah memiliki pemetaan aktif."),
                    "type": "notification",
                }}

    @api.onchange("source_uom_id", "product_id", "active")
    def _onchange_mapping_units(self):
        for mapping in self:
            if not mapping.active:
                continue
            if mapping.source_uom_id and not mapping.source_uom_id.active:
                return {"warning": {
                    "title": _("Satuan sumber tidak aktif"),
                    "message": _("Pilih satuan sumber yang masih aktif."),
                    "type": "notification",
                }}
            if mapping.product_id and not mapping.product_id.active:
                return {"warning": {
                    "title": _("Produk acuan tidak aktif"),
                    "message": _("Pilih produk acuan yang masih aktif."),
                    "type": "notification",
                }}

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for incoming in vals_list:
            values = dict(incoming, source_code=_normalize_code(incoming.get("source_code")))
            if values.get("product_id") and not values.get("reference_uom_id"):
                product = self.env["mtj.product"].browse(values["product_id"])
                values["reference_uom_id"] = product.uom_id.id
            self._check_mapping_input(values)
            prepared.append(values)
        return super().create(prepared)

    def write(self, values):
        incoming = dict(values)
        if "source_code" in incoming:
            incoming["source_code"] = _normalize_code(incoming["source_code"])
        for mapping in self:
            record_update = dict(incoming)
            record_values = {}
            for field_name in ("source", "source_code", "source_uom_id", "product_id", "reference_uom_id", "factor", "approval_basis"):
                value = record_update.get(field_name, mapping[field_name])
                if mapping._fields[field_name].type == "many2one" and field_name not in record_update:
                    value = value.id
                record_values[field_name] = value
            if "product_id" in record_update and "reference_uom_id" not in record_update and record_update["product_id"]:
                product = self.env["mtj.product"].browse(record_update["product_id"])
                record_values["reference_uom_id"] = product.uom_id.id
                record_update["reference_uom_id"] = product.uom_id.id
            self._check_mapping_input(record_values)
            super(UomMapping, mapping).write(record_update)
        return True

    @api.model
    def _check_mapping_input(self, values):
        missing = []
        for field_name, label in (
            ("source", _("Asal data")),
            ("source_code", _("Kode produk pada sumber")),
            ("source_uom_id", _("Satuan dari sumber")),
            ("product_id", _("Produk acuan")),
            ("reference_uom_id", _("Satuan acuan")),
            ("approval_basis", _("Dasar persetujuan")),
        ):
            if not values.get(field_name):
                missing.append(label)
        if missing:
            raise ValidationError(_("Lengkapi kolom wajib berikut sebelum menyimpan: %s.") % ", ".join(missing))
        factor = values.get("factor", 1)
        if not isfinite(factor) or factor <= 0:
            raise ValidationError(_("Jumlah satuan acuan harus berupa angka lebih besar dari nol."))
        if not (values.get("approval_basis") or "").strip():
            raise ValidationError(_("Dasar persetujuan wajib diisi dengan alasan atau rujukan yang jelas."))

    @api.constrains(
        "source_code", "source_uom_id", "product_id", "reference_uom_id",
        "factor", "approval_basis", "active",
    )
    def _check_mapping_values(self):
        for mapping in self:
            if not mapping.source_code or not (mapping.approval_basis or "").strip():
                raise ValidationError(_("Kode sumber dan dasar persetujuan wajib diisi."))
            if not isfinite(mapping.factor) or mapping.factor <= 0:
                raise ValidationError(_("Faktor konversi harus berupa angka berhingga di atas nol."))
            if not mapping.active:
                continue
            mapping.product_id._check_available_for_new_transaction()
            for unit in (mapping.source_uom_id, mapping.reference_uom_id):
                if not unit.exists() or not unit.active:
                    raise ValidationError(_("Satuan sumber dan acuan harus menggunakan satuan Odoo yang aktif."))
            if mapping.reference_uom_id != mapping.product_id.uom_id:
                raise ValidationError(_("Satuan acuan pemetaan harus sama dengan satuan acuan produk."))

    @api.model
    def _find_approved(self, source, source_code, source_uom):
        """Return the active approved mapping for one normalized source key."""
        source_uom.ensure_one()
        mapping = self.search([
            ("source", "=", source),
            ("source_code", "=", _normalize_code(source_code)),
            ("source_uom_id", "=", source_uom.id),
            ("source_uom_id.active", "=", True),
            ("reference_uom_id.active", "=", True),
            ("product_id.active", "=", True),
            ("active", "=", True),
        ], limit=1)
        return mapping.filtered(lambda rule: rule.reference_uom_id == rule.product_id.uom_id)


class UomMappingWizard(models.TransientModel):
    _name = "mtj.uom.mapping.wizard"
    _description = "Tambah Pemetaan Satuan"

    source = fields.Selection(
        [("ketoko", "Ketoko (Uji)"), ("marketplace", "Marketplace (Uji)")],
        string="Asal Data",
    )
    source_code = fields.Char(string="Kode Produk pada Sumber")
    source_uom_id = fields.Many2one("uom.uom", string="Satuan dari Sumber")
    product_id = fields.Many2one("mtj.product", string="Produk Acuan")
    reference_uom_id = fields.Many2one(
        related="product_id.uom_id", string="Satuan Acuan", readonly=True
    )
    factor = fields.Float(string="Jumlah Satuan Acuan", default=1)
    approval_basis = fields.Text(string="Dasar Persetujuan")
    active = fields.Boolean(string="Aktifkan Pemetaan", default=True)

    @api.onchange("source_code")
    def _onchange_source_code(self):
        entered_code = self.source_code
        self.source_code = _normalize_code(entered_code)
        if entered_code and not self.source_code:
            return {"warning": {
                "title": _("Kode produk sumber belum diisi"),
                "message": _("Masukkan kode produk yang digunakan oleh sumber data."),
                "type": "notification",
            }}

    @api.onchange("factor")
    def _onchange_factor(self):
        if not isfinite(self.factor or 0) or self.factor <= 0:
            return {"warning": {
                "title": _("Faktor konversi tidak valid"),
                "message": _("Jumlah satuan acuan harus lebih besar dari nol."),
                "type": "notification",
            }}

    @api.onchange("approval_basis")
    def _onchange_approval_basis(self):
        if self.approval_basis and not self.approval_basis.strip():
            return {"warning": {
                "title": _("Dasar persetujuan belum diisi"),
                "message": _("Catat alasan atau rujukan persetujuan pemetaan."),
                "type": "notification",
            }}

    @api.onchange("source", "source_code", "source_uom_id", "active")
    def _onchange_existing_active_mapping(self):
        for wizard in self:
            if not wizard.active or not wizard.source or not wizard.source_code or not wizard.source_uom_id:
                continue
            duplicate = self.env["mtj.uom.mapping"].search_count([
                ("source", "=", wizard.source),
                ("source_code", "=", _normalize_code(wizard.source_code)),
                ("source_uom_id", "=", wizard.source_uom_id.id),
                ("active", "=", True),
            ])
            if duplicate:
                return {"warning": {
                    "title": _("Pemetaan aktif sudah tersedia"),
                    "message": _("Sumber, kode produk, dan satuan ini sudah memiliki pemetaan aktif."),
                    "type": "notification",
                }}

    def action_create_mapping(self):
        self.ensure_one()
        values = {
            "source": self.source,
            "source_code": _normalize_code(self.source_code),
            "source_uom_id": self.source_uom_id.id,
            "product_id": self.product_id.id,
            "reference_uom_id": self.reference_uom_id.id,
            "factor": self.factor,
            "approval_basis": self.approval_basis,
            "active": self.active,
        }
        mapping_model = self.env["mtj.uom.mapping"]
        mapping_model._check_mapping_input(values)
        if self.active and mapping_model.search_count([
            ("source", "=", self.source),
            ("source_code", "=", values["source_code"]),
            ("source_uom_id", "=", self.source_uom_id.id),
            ("active", "=", True),
        ]):
            raise ValidationError(_("Pemetaan aktif untuk sumber, kode, dan satuan ini sudah tersedia."))
        mapping_model.create(values)
        return {"type": "ir.actions.act_window_close"}
