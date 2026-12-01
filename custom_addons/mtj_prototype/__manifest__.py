{
    "name": "Toko Maju Jaya",
    "summary": "Prototipe IF3141 K01 G05 dengan data sintetis",
    "description": "Prototipe Odoo untuk pencatatan pesanan WhatsApp, katalog produk, akses pengguna, dan pengujian alur operasional Toko Maju Jaya.",
    "version": "17.0.1.0.0",
    "license": "LGPL-3",
    "author": "IF3141 K01 G05",
    "category": "Operations",
    "depends": ["base", "web", "uom"],
    "application": True,
    "assets": {
        "web.assets_backend": [
            "mtj_prototype/static/src/scss/order_search.scss",
        ],
    },
    "data": [
        "security/groups.xml",
        "security/ir.model.access.csv",
        "security/account_rules.xml",
        "views/menus.xml",
        "views/account_assignment_views.xml",
        "views/master_data_views.xml",
        "views/order_views.xml",
        "data/order_sequence.xml",
        "data/test_accounts.xml",
        "data/master_data.xml",
    ],
}
