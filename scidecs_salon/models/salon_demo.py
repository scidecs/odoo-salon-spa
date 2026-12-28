# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, models

from . import compat


class SalonDemo(models.AbstractModel):
    """Example data, loaded only into databases created with demo data. Every name is invented."""
    _inherit = "salon.board"

    @api.model
    def _load_demo(self):
        env, company = self.env, self.env.company
        branch = env["salon.branch"]._get(company)
        branch.write({"open_from": 9, "open_to": 20, "fee_percent": 50, "cashback_percent": 2, "referral_bonus": 200, "phone": "+91 90000 10000"})
        env["salon.room"].create([dict(name=n, kind=k, places=p, branch_id=branch.id) for n, k, p in (
            ("Chair 1", "chair", 1), ("Chair 2", "chair", 1), ("Chair 3", "chair", 1), ("Nail Table", "nails", 1), ("Lotus Room", "room", 1), ("Couple Room", "couple", 2))])
        grades = {n: env["salon.grade"].create({"name": n}) for n in ("Junior", "Senior", "Master")}
        skills = {n: env["salon.skill"].create({"name": n, "color": i + 1}) for i, n in enumerate(("Cutting", "Colouring", "Facials", "Nails", "Swedish", "Deep Tissue"))}
        cats = {n: env["salon.service.category"].create({"name": n, "kind": k}) for n, k in (("Hair", "hair"), ("Skin", "beauty"), ("Nails", "nails"), ("Massage", "spa"))}
        stock = {n: env["product.product"].create(dict(compat.storable_values(env), name=n, standard_price=c, list_price=p)) for n, c, p in (
            ("Colour Tube 60 ml", 180, 0), ("Developer Cream", 90, 0), ("Facial Kit", 220, 0), ("Massage Oil", 60, 0), ("Argan Shampoo", 350, 650), ("Hair Serum", 280, 550))}
        services = {}
        for name, cat, price, minutes, skill, room, extra, materials in (
                ("Haircut and Styling", "Hair", 800, 45, "Cutting", "chair", {"repeat_days": 35}, ()),
                ("Root Colour", "Hair", 2200, 90, "Colouring", "chair", {"set_after": 30, "set_minutes": 35, "repeat_days": 35, "patch_days": 180}, (("Colour Tube 60 ml", 1), ("Developer Cream", 1))),
                ("Hair Spa", "Hair", 1500, 60, "Cutting", "chair", {}, (("Argan Shampoo", 1),)),
                ("Beard Trim", "Hair", 300, 20, "Cutting", "chair", {"repeat_days": 21}, ()),
                ("Glow Facial", "Skin", 1800, 60, "Facials", "room", {"repeat_days": 30}, (("Facial Kit", 1),)),
                ("Manicure", "Nails", 700, 45, "Nails", "nails", {}, ()),
                ("Swedish Massage", "Massage", 2500, 60, "Swedish", "room", {"clean_minutes": 10, "advice": "Fever or recent surgery."}, (("Massage Oil", 1),)),
                ("Deep Tissue Massage", "Massage", 3000, 60, "Deep Tissue", "room", {"clean_minutes": 10}, (("Massage Oil", 1),))):
            services[name] = env["salon.service"].create(dict(extra, name=name, category_id=cats[cat].id, price=price, minutes=minutes, room_kind=room,
                skill_ids=[(6, 0, skills[skill].ids)], material_ids=[(0, 0, {"product_id": stock[m].id, "quantity": q}) for m, q in materials]))
        services["Haircut and Styling"].write({"addon_ids": [(6, 0, (services["Hair Spa"] | services["Beard Trim"]).ids)],
                                               "grade_ids": [(0, 0, {"grade_id": grades["Master"].id, "price": 1200}), (0, 0, {"grade_id": grades["Junior"].id, "price": 500})]})
        services["Swedish Massage"].upgrade_id = services["Deep Tissue Massage"]

        Plan = env["salon.pay.plan"]
        both = Plan.create({"name": "Salary and Commission", "terms": "both", "upsell_percent": 5, "rule_ids": [
            (0, 0, {"applies": "services", "value": 10}), (0, 0, {"applies": "products", "value": 8}), (0, 0, {"applies": "package", "value": 3}), (0, 0, {"applies": "topup", "value": 1})],
            "slab_ids": [(0, 0, {"amount": 100000, "rate": 12}), (0, 0, {"amount": 200000, "rate": 15})]})
        share = Plan.create({"name": "Share of Revenue", "terms": "share", "share": 40, "after_materials": True, "rule_ids": [(0, 0, {"applies": "products", "value": 10})]})
        Plan.create({"name": "Fixed Salary", "terms": "salary"})
        people = {}
        for i, (name, role, grade, gender, has, plan, salary) in enumerate((
                ("Aarti Nair", "stylist", "Master", "female", ("Cutting", "Colouring"), both, 32000), ("Rohan Das", "barber", "Senior", "male", ("Cutting",), both, 24000),
                ("Meera Iyer", "beautician", "Senior", "female", ("Facials", "Nails"), both, 22000), ("Tenzin Lama", "therapist", "Senior", "female", ("Swedish", "Deep Tissue"), share, 0),
                ("Kabir Sen", "therapist", "Junior", "male", ("Swedish",), both, 18000))):
            people[name] = env["salon.staff"].create({"name": name, "role": role, "grade_id": grades[grade].id, "gender": gender, "plan_id": plan.id, "salary": salary, "color": i + 1,
                "skill_ids": [(6, 0, sum((skills[s] for s in has), env["salon.skill"]).ids)]})
        clients = {n: env["salon.client"].create({"name": n, "phone": "+91 90000 2%04d" % i, "gender": g, "marketing_ok": True, "allergies": a}) for i, (n, g, a) in enumerate((
            ("Ananya Rao", "female", False), ("Vivek Menon", "male", False), ("Sara Thomas", "female", "Ammonia"), ("Priya Kulkarni", "female", False),
            ("Arjun Bose", "male", False), ("Nisha Verma", "female", False), ("Leela Joseph", "female", False), ("Farhan Ali", "male", False)))}
        env["salon.patch.test"].create({"client_id": clients["Ananya Rao"].id, "date": branch._today() - timedelta(days=20)})
        family = env["salon.family"].create({"name": "Rao Family", "payer_id": clients["Ananya Rao"].id})
        clients["Leela Joseph"].family_id = family
        env["salon.topup.plan"].create([{"name": "Silver Credit", "pay": 5000, "bonus": 500}, {"name": "Gold Credit", "pay": 10000, "bonus": 2000}])
        env["salon.package"].create([
            {"name": "5 Facials, Pay for 4", "price": 7200, "line_ids": [(0, 0, {"service_ids": [(6, 0, services["Glow Facial"].ids)], "sessions": 5})]},
            {"name": "10 Massages", "price": 20000, "line_ids": [(0, 0, {"service_ids": [(6, 0, (services["Swedish Massage"] | services["Deep Tissue Massage"]).ids)], "sessions": 10})]}])
        env["salon.membership.plan"].create({"name": "Gold Member", "price": 4999, "months": 12, "service_discount": 15, "product_discount": 10, "bonus": 500})
        env["salon.offer"].create([
            {"name": "First Visit", "kind": "percent", "value": 20, "who": "first"},
            {"name": "Cut and Spa Set", "kind": "combo", "value": 1900, "service_ids": [(6, 0, (services["Haircut and Styling"] | services["Hair Spa"]).ids)]},
            {"name": "Festive Code", "kind": "amount", "value": 300, "code": "FESTIVE300", "min_amount": 2000}])

        # Today's board: a colour with a haircut inside its setting time, finished and running visits, and bookings still to come.
        today = branch._today()
        for client, service, person, hour, step in (
                ("Ananya Rao", "Root Colour", "Aarti Nair", 10, 2), ("Farhan Ali", "Beard Trim", "Aarti Nair", 10.5, 3), ("Priya Kulkarni", "Haircut and Styling", "Aarti Nair", 12, 1), ("Nisha Verma", "Haircut and Styling", "Aarti Nair", 15, 0),
                ("Vivek Menon", "Beard Trim", "Rohan Das", 9.5, 3), ("Arjun Bose", "Haircut and Styling", "Rohan Das", 11, 2), ("Farhan Ali", "Hair Spa", "Rohan Das", 14, 0),
                ("Sara Thomas", "Glow Facial", "Meera Iyer", 11, 1), ("Leela Joseph", "Manicure", "Meera Iyer", 13.5, 0),
                ("Priya Kulkarni", "Swedish Massage", "Tenzin Lama", 14, 0), ("Leela Joseph", "Deep Tissue Massage", "Tenzin Lama", 10, 3), ("Vivek Menon", "Swedish Massage", "Kabir Sen", 16, 0)):
            booking = env["salon.booking"].create({"client_id": clients[client].id, "branch_id": branch.id, "allow_exception": True, "line_ids": [
                (0, 0, {"service_id": services[service].id, "staff_id": people[person].id, "start": branch._at(today, hour)})]})
            if step:
                booking.action_arrived()
            if step > 1:
                booking.action_start()
            if step > 2:
                booking.action_finish()
        env["salon.waiting"].create({"client_id": clients["Arjun Bose"].id, "branch_id": branch.id, "service_ids": [(6, 0, services["Swedish Massage"].ids)], "date_from": today, "date_to": today + timedelta(days=2)})
        month = today.replace(day=1)
        env["salon.target"].create({"staff_id": people["Aarti Nair"].id, "date_from": month, "date_to": (month + timedelta(days=32)).replace(day=1) - timedelta(days=1), "goal": 150000,
                                    "step_ids": [(0, 0, {"percent": 80, "reward": 2000}), (0, 0, {"percent": 100, "reward": 5000})]})
        # Money needs a chart of accounts, which a new company may not have yet.
        journal = env["account.journal"].search([("type", "in", ("cash", "bank")), ("company_id", "=", company.id)], limit=1)
        if journal and clients["Ananya Rao"].partner_id.property_account_receivable_id:
            env["salon.credit"]._topup(clients["Ananya Rao"], 5000, journal, plan=env["salon.topup.plan"].search([("name", "=", "Silver Credit")], limit=1))
        return True
