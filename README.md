# Salon & Spa Manager

Bookings, packages, client credit, offers and staff commission for salons and spas, inside Odoo. Free, LGPL-3, for Odoo
17, 18, 19 and 20, Community and Enterprise. Published by [Scidecs](https://www.scidecs.com).

## Install

Copy `scidecs_salon` into your addons folder, restart Odoo, update the apps list and install **Salon & Spa Manager**.
Invoicing and Inventory are installed with it. Set up a chart of accounts before you take money.
The user *Administrator* gets the role *Salon Manager*; give roles to others in their user form.

## Set up

1. **Settings > Branches.** Opening hours, time zone, chairs and rooms, house rules.
2. **Settings > Services.** On an empty day board, *Load Starter Services* adds a list you can change. Set price, minutes, taxes,
   skills, room and materials.
3. **Team > Staff.** Skills, grade, weekly hours, and an Odoo user if the person should see their own bookings.
4. **Settings > Pay Plans.** Terms, commission, monthly steps. Choose the plan and salary on each person.
5. **Offers and Plans.** Packages, memberships, top-up plans and offers.

## How it works

- **Day board.** One column per person. Press a free time to book, or a booking to open it.
- **New booking.** Choose the client and services; the app lists times when somebody with the right skill and a room are free.
- **Visit.** Arrived, in service, done. *Done* takes the materials from stock and saves the formula on the client.
- **Bill.** Filled from the booking. Packages, member rates, offers and credit are applied before payment. *Finish* posts an
  Odoo invoice with the same lines and totals, and matches the payments.
- **Pay.** Each finished bill creates the earnings of the people on it. A statement adds salary, steps and targets, and takes
  off advances. *Confirm* posts a journal entry.

## Rules worth knowing

| Subject | Rule |
|---|---|
| Double booking | Refused by the server for people and rooms, also when two people book at the same moment |
| Setting time | The person is free while a colour sets, the chair is not |
| Paid credit | A customer advance in your accounts. It never expires and can be refunded |
| Bonus credit | A discount, not money. It can expire and is not paid out |
| Family | One person pays; members use the credit and packages. A bill paid from family credit is made out to that person |
| Member rate and offer | The better one counts, unless the offer may be added |
| Which offer | The one that saves the client most, or the code that was typed |
| Commission | The most exact rule wins: service or product, then category, then all |
| Package session | Costs nothing on the bill. Commission is on the session's share of the package price |
| Reopen a bill | Only after its invoice was cancelled or credited. Stock, credit, sessions and commission go back |

## Who can do what

| | Stylist or therapist | Reception | Manager |
|---|---|---|---|
| Bookings | their own | all | all |
| Clients, allergies and formulas | clients they treat | all | all |
| Bills, credit, gift cards | no | yes | yes |
| Discount | no | up to the limit of the branch | any |
| Prices, offers, packages, plans | no | read | yes |
| Pay | their own earnings and statements | no | yes |
| Refund credit, reopen bills | no | no | yes |

## Limits to know about

- No online booking page and no till screen. Bookings are made by staff.
- WhatsApp opens a chat with the text filled in; somebody presses send. Email reminders are sent by Odoo.
- No tax rate is built in. Services use the taxes you choose. Ask your accountant about tax on advances and gift cards.
- Package and membership income is booked when it is sold, not when sessions are used.
- Materials are counted in the unit of the product. To count grams or millilitres, use a product with that unit.
- Pay statements do not work out PF, ESI, income tax or other deductions. Add them as lines, or use a payroll app.
- Health notes are visible to staff who treat the client. Ask the client before you store them.

## Development

`scripts/make_series.py <17|18|19|20> <dest>` writes the module for one Odoo version. The tests need no demo data.

## Usage reporting and update alerts

The app sends nothing until an administrator allows it. After an install or upgrade from Apps, an administrator is asked once:
*Allow* or *No thanks*. Leaving the page counts as no. The answer can be changed in *Salon & Spa > Updates & Alerts*.

If allowed, the app sends Scidecs a short report once a day and shows new versions and critical fixes on that screen. The report contains
an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts for this app and an alert contact if you entered one.
Never clients, health notes, bookings, staff, prices or amounts. Scidecs may look up public information about your company to understand who uses its apps.
Privacy policy: https://www.scidecs.com/privacy

Each administrator gets one to-do per new version, removed after the upgrade.
