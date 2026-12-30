# -*- coding: utf-8 -*-
{
    "name": "Salon & Spa Manager",
    "summary": "Bookings, packages, credit, offers and staff commission",
    "description": """
Salon & Spa Manager
===================
Bookings, packages, client credit, offers and staff commission for salons and spas. Free, for Odoo 17, 18, 19 and 20,
Community and Enterprise.

What this app sends: nothing, until an administrator allows it. It then sends Scidecs, once a day and after an update,
an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts for this app and an alert contact if you entered one.
Never clients, health notes, bookings, staff, prices or amounts. Scidecs may look up public information about your company to understand who uses its apps.
Privacy policy: www.scidecs.com/privacy
""",
    "version": "19.0.1.0.2",
    "category": "Services",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-salon-spa",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "web", "mail", "product", "account", "stock"],
    "data": [
        "security/salon_groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/salon_data.xml",
        "report/salon_reports.xml",
        "views/salon_wizard_views.xml",
        "views/salon_setup_views.xml",
        "views/salon_staff_views.xml",
        "views/salon_client_views.xml",
        "views/salon_booking_views.xml",
        "views/salon_bill_views.xml",
        "views/salon_offer_views.xml",
        "views/salon_pay_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
        "data/salon_setup.xml",
    ],
    "demo": ["demo/salon_demo.xml"],
    "assets": {
        "web.assets_backend": [
            "scidecs_salon/static/src/board/board.scss",
            "scidecs_salon/static/src/board/board.js",
            "scidecs_salon/static/src/board/board.xml",
        ],
    },
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
