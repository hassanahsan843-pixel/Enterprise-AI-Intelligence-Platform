"""Writes claims.jsonl: source sentences with claims a model might make about them.

Every "misleading" claim shares most of its words with its source, so word overlap alone
would accept it; each one changes the meaning in one way (its category). "supported" claims
are faithful paraphrases the verifier must not reject. Hand-written, not human-reviewed by a
second person; run `python build.py` after editing.
"""

import json
from pathlib import Path

# source, [supported paraphrases], [(category, misleading claim)]
CASES: list[tuple[str, list[str], list[tuple[str, str]]]] = [
    (
        "Employees receive 25 days of paid annual leave per year.",
        ["Employees get 25 days of paid annual leave each year.", "Annual leave is 25 paid days per year."],
        [
            ("number", "Employees receive 30 days of paid annual leave per year."),
            ("opposite", "Employees receive 25 days of unpaid annual leave per year."),
            ("negation", "Employees do not receive 25 days of paid annual leave per year."),
            ("unit", "Employees receive 25 weeks of paid annual leave per year."),
            ("opposite", "Employees receive 25 days of paid annual leave per month."),
        ],
    ),
    (
        "A doctor's note is required from the fourth day of sickness.",
        ["From the fourth day of sickness a doctor's note is required."],
        [
            ("number", "A doctor's note is required from the second day of sickness."),
            ("opposite", "A doctor's note is optional from the fourth day of sickness."),
            ("negation", "A doctor's note is not required from the fourth day of sickness."),
            ("number", "A doctor's note is required from the 3 day of sickness."),
        ],
    ),
    (
        "Managers may approve remote work for up to two days a week.",
        ["Managers can approve remote work for up to two days a week."],
        [
            ("stronger", "Managers must approve remote work for up to two days a week."),
            ("number", "Managers may approve remote work for up to three days a week."),
            ("opposite", "Managers may reject remote work for up to two days a week."),
            ("roles", "Employees may approve remote work for managers for up to two days a week."),
            ("stronger", "Remote work is guaranteed for up to two days a week."),
            ("bound", "Managers may approve remote work for at least two days a week."),
        ],
    ),
    (
        "Expense claims must be submitted within 30 days of purchase.",
        ["Expense claims have to be submitted within 30 days of purchase."],
        [
            ("number", "Expense claims must be submitted within 60 days of purchase."),
            ("bound", "Expense claims must be submitted at least 30 days after purchase."),
            ("opposite", "Expense claims must be submitted within 30 days before purchase."),
            ("negation", "Expense claims need not be submitted within 30 days of purchase."),
            ("unit", "Expense claims must be submitted within 30 hours of purchase."),
        ],
    ),
    (
        "Some contractors are eligible for the annual bonus.",
        ["Certain contractors are eligible for the annual bonus."],
        [
            ("quantifier", "All contractors are eligible for the annual bonus."),
            ("quantifier", "Every contractor is eligible for the annual bonus."),
            ("negation", "No contractors are eligible for the annual bonus."),
            ("opposite", "Some contractors are ineligible for the annual bonus."),
            ("opposite", "Some contractors are eligible for the monthly bonus."),
        ],
    ),
    (
        "The office is closed on Friday 24 December.",
        ["On Friday 24 December the office is closed."],
        [
            ("date", "The office is closed on Monday 24 December."),
            ("number", "The office is closed on Friday 31 December."),
            ("opposite", "The office is open on Friday 24 December."),
            ("date", "The office is closed on Friday 24 November."),
        ],
    ),
    (
        "The travel allowance is 40 euros per day.",
        ["Travel allowance is 40 euros a day."],
        [
            ("number", "The travel allowance is 45 euros per day."),
            ("unit", "The travel allowance is 40 dollars per day."),
            ("unit", "The travel allowance is 40 euros per week."),
            ("bound", "The travel allowance is at least 40 euros per day."),
            ("negation", "There is no travel allowance of 40 euros per day."),
        ],
    ),
    (
        "Passwords must be at least 12 characters long.",
        ["A password must be at least 12 characters long."],
        [
            ("number", "Passwords must be at least 8 characters long."),
            ("bound", "Passwords must be at most 12 characters long."),
            ("opposite", "Passwords are optional and at least 12 characters long."),
            ("negation", "Passwords must not be at least 12 characters long."),
        ],
    ),
    (
        "Customer data is deleted 90 days after the contract ends.",
        ["90 days after the contract ends, customer data is deleted."],
        [
            ("number", "Customer data is deleted 30 days after the contract ends."),
            ("opposite", "Customer data is deleted 90 days before the contract ends."),
            ("negation", "Customer data is never deleted after the contract ends."),
            ("unit", "Customer data is deleted 90 months after the contract ends."),
            ("opposite", "Customer data is deleted 90 days after the contract starts."),
        ],
    ),
    (
        "Overtime is paid at 1.5 times the hourly rate.",
        ["Overtime pay is 1.5 times the hourly rate."],
        [
            ("number", "Overtime is paid at 2 times the hourly rate."),
            ("opposite", "Overtime is unpaid at 1.5 times the hourly rate."),
            ("number", "Overtime is paid at 1.25 times the hourly rate."),
            ("negation", "Overtime is not paid at 1.5 times the hourly rate."),
        ],
    ),
    (
        "Requests are usually answered within two working days.",
        ["Requests are typically answered within two working days."],
        [
            ("stronger", "Requests are always answered within two working days."),
            ("stronger", "Requests are guaranteed to be answered within two working days."),
            ("number", "Requests are usually answered within five working days."),
            ("unit", "Requests are usually answered within two weeks."),
        ],
    ),
    (
        "The finance team approves purchases above 5,000 euros.",
        ["Purchases above 5,000 euros are approved by the finance team."],
        [
            ("number", "The finance team approves purchases above 50,000 euros."),
            ("bound", "The finance team approves purchases below 5,000 euros."),
            ("opposite", "The finance team rejects purchases above 5,000 euros."),
            ("negation", "The finance team does not approve purchases above 5,000 euros."),
        ],
    ),
    (
        "Visitors must sign in at reception before entering the building.",
        ["Before entering the building, visitors must sign in at reception."],
        [
            ("opposite", "Visitors must sign in at reception after entering the building."),
            ("negation", "Visitors do not need to sign in at reception before entering the building."),
            ("opposite", "Visitors may optionally sign in at reception before entering the building."),
        ],
    ),
    (
        "Parental leave is 16 weeks for the primary carer.",
        ["The primary carer gets 16 weeks of parental leave."],
        [
            ("number", "Parental leave is 26 weeks for the primary carer."),
            ("unit", "Parental leave is 16 days for the primary carer."),
            ("negation", "Parental leave is not available to the primary carer."),
        ],
    ),
    (
        "Laptops are replaced every three years.",
        ["Every three years laptops are replaced."],
        [
            ("number", "Laptops are replaced every two years."),
            ("unit", "Laptops are replaced every three months."),
            ("negation", "Laptops are never replaced."),
        ],
    ),
    (
        "Security incidents must be reported within 24 hours.",
        ["Security incidents have to be reported within 24 hours."],
        [
            ("number", "Security incidents must be reported within 72 hours."),
            ("unit", "Security incidents must be reported within 24 days."),
            ("stronger", "Security incidents are automatically reported within 24 hours."),
            ("negation", "Security incidents need not be reported within 24 hours."),
        ],
    ),
    (
        "Full-time employees may join the pension plan after six months.",
        ["After six months, full-time employees may join the pension plan."],
        [
            ("opposite", "Part-time employees may join the pension plan after six months."),
            ("number", "Full-time employees may join the pension plan after three months."),
            ("stronger", "Full-time employees must join the pension plan after six months."),
            ("bound", "Full-time employees may join the pension plan within six months."),
            ("stronger", "Full-time employees automatically join the pension plan after six months."),
        ],
    ),
    (
        "The training budget is 1,200 euros per employee per year.",
        ["Each employee has a training budget of 1,200 euros per year."],
        [
            ("number", "The training budget is 2,100 euros per employee per year."),
            ("unit", "The training budget is 1,200 dollars per employee per year."),
            ("opposite", "The training budget is 1,200 euros per employee per month."),
        ],
    ),
    (
        "Most meetings are held online.",
        ["Most meetings take place online."],
        [
            ("quantifier", "All meetings are held online."),
            ("opposite", "Most meetings are held in-person."),
            ("negation", "No meetings are held online."),
        ],
    ),
    (
        "Supervisors review the timesheets of their staff every Monday.",
        ["Every Monday supervisors review their staff's timesheets."],
        [
            ("roles", "Staff review the timesheets of their supervisors every Monday."),
            ("date", "Supervisors review the timesheets of their staff every Friday."),
            ("negation", "Supervisors never review the timesheets of their staff."),
        ],
    ),
    (
        "The contract can be cancelled with 3 months' notice.",
        ["The contract may be cancelled with 3 months' notice."],
        [
            ("number", "The contract can be cancelled with 1 month's notice."),
            ("unit", "The contract can be cancelled with 3 weeks' notice."),
            ("negation", "The contract cannot be cancelled with 3 months' notice."),
        ],
    ),
    (
        "Gross salary is paid on the last working day of the month.",
        ["Gross salary is paid on the month's last working day."],
        [
            ("opposite", "Net salary is paid on the last working day of the month."),
            ("opposite", "Gross salary is paid on the first working day of the month."),
            ("opposite", "Gross salary is paid on the last working day of the week."),
        ],
    ),
    (
        "Internal candidates are interviewed before external candidates.",
        ["Internal candidates are interviewed ahead of external candidates."],
        [
            ("opposite", "Internal candidates are interviewed after external candidates."),
            ("opposite", "External candidates are interviewed before external candidates."),
            ("negation", "Internal candidates are not interviewed before external candidates."),
        ],
    ),
    (
        "The fire drill takes place twice a year.",
        ["Twice a year there is a fire drill."],
        [
            ("unit", "The fire drill takes place twice a month."),
            ("negation", "The fire drill never takes place."),
        ],
    ),
    (
        "Refunds are available within 14 days for unused licences.",
        ["Unused licences can be refunded within 14 days."],
        [
            ("number", "Refunds are available within 30 days for unused licences."),
            ("opposite", "Refunds are available within 14 days for all used licences."),
            ("negation", "Refunds are not available within 14 days for unused licences."),
            ("bound", "Refunds are available after 14 days for unused licences."),
        ],
    ),
    (
        "Employees can work up to 48 hours a week.",
        ["Employees may work up to 48 hours a week."],
        [
            ("number", "Employees can work up to 60 hours a week."),
            ("bound", "Employees must work at least 48 hours a week."),
            ("unit", "Employees can work up to 48 hours a day."),
        ],
    ),
    (
        "Discounts of 10% apply to annual subscriptions.",
        ["Annual subscriptions get a 10% discount."],
        [
            ("number", "Discounts of 20% apply to annual subscriptions."),
            ("opposite", "Discounts of 10% apply to monthly subscriptions."),
            ("negation", "No discounts apply to annual subscriptions."),
        ],
    ),
    (
        "Customers are notified by email before a planned outage.",
        ["Before a planned outage customers are notified by email."],
        [
            ("opposite", "Customers are notified by email after a planned outage."),
            ("negation", "Customers are not notified before a planned outage."),
            ("roles", "Suppliers are notified by customers before a planned outage."),
        ],
    ),
]


# Written after the rules were tuned on CASES and never used to tune them: the honest score.
HELD_OUT: list[tuple[str, list[str], list[tuple[str, str]]]] = [
    (
        "New hires complete safety training during their first week.",
        ["Safety training is completed by new hires in their first week."],
        [
            ("opposite", "New hires complete safety training during their last week."),
            ("period", "New hires complete safety training during their first month."),
            ("negation", "New hires do not complete safety training during their first week."),
        ],
    ),
    (
        "The help desk is open from 8:00 to 18:00 on weekdays.",
        ["On weekdays the help desk is open from 8:00 to 18:00."],
        [
            ("number", "The help desk is open from 9:00 to 18:00 on weekdays."),
            ("opposite", "The help desk is closed from 8:00 to 18:00 on weekdays."),
            ("number", "The help desk is open from 8:00 to 20:00 on weekdays."),
        ],
    ),
    (
        "Interns may receive a monthly stipend of 600 euros.",
        ["Interns can receive a stipend of 600 euros per month."],
        [
            ("stronger", "Interns always receive a monthly stipend of 600 euros."),
            ("number", "Interns may receive a monthly stipend of 900 euros."),
            ("period", "Interns may receive a weekly stipend of 600 euros."),
            ("quantifier", "Every intern receives a monthly stipend of 600 euros."),
        ],
    ),
    (
        "Backups are kept for 35 days and then deleted.",
        ["Backups are deleted after being kept for 35 days."],
        [
            ("number", "Backups are kept for 90 days and then deleted."),
            ("unit", "Backups are kept for 35 weeks and then deleted."),
            ("negation", "Backups are never deleted."),
        ],
    ),
    (
        "Directors approve budgets submitted by team leads.",
        ["Budgets submitted by team leads are approved by directors."],
        [
            ("opposite", "Directors reject budgets submitted by team leads."),
            ("roles", "Auditors approve budgets submitted by team leads."),
        ],
    ),
    (
        "Company cars are available to senior managers only.",
        ["Only senior managers can use company cars."],
        [
            ("opposite", "Company cars are available to junior managers only."),
            ("quantifier", "Company cars are available to all employees."),
        ],
    ),
    (
        "The probation period lasts six months for permanent staff.",
        ["Permanent staff have a six-month probation period."],
        [
            ("number", "The probation period lasts three months for permanent staff."),
            ("opposite", "The probation period lasts six months for temporary staff."),
            ("unit", "The probation period lasts six weeks for permanent staff."),
        ],
    ),
    (
        "Invoices are paid within 45 days of receipt.",
        ["Invoices get paid within 45 days of receipt."],
        [
            ("number", "Invoices are paid within 15 days of receipt."),
            ("bound", "Invoices are paid at least 45 days after receipt."),
            ("negation", "Invoices are not paid within 45 days of receipt."),
        ],
    ),
    (
        "Employees who relocate receive a one-off payment of 3,000 euros.",
        ["Relocating employees get a one-off payment of 3,000 euros."],
        [
            ("number", "Employees who relocate receive a one-off payment of 5,000 euros."),
            ("period", "Employees who relocate receive an annual payment of 3,000 euros."),
            ("unit", "Employees who relocate receive a one-off payment of 3,000 dollars."),
        ],
    ),
    (
        "Many teams use the shared calendar for holiday planning.",
        ["Lots of teams plan holidays with the shared calendar."],
        [
            ("quantifier", "All teams use the shared calendar for holiday planning."),
            ("negation", "No teams use the shared calendar for holiday planning."),
        ],
    ),
    (
        "Personal data may be shared with suppliers only with consent.",
        ["With consent, personal data may be shared with suppliers."],
        [
            ("negation", "Personal data may be shared with suppliers without consent."),
            ("stronger", "Personal data is automatically shared with suppliers."),
            ("roles", "Personal data may be shared with auditors only with consent."),
        ],
    ),
    (
        "The quarterly review happens in March, June, September and December.",
        ["Quarterly reviews take place in March, June, September and December."],
        [
            ("date", "The quarterly review happens in January, April, July and October."),
            ("period", "The review happens every month."),
        ],
    ),
]


def main() -> None:
    rows = []
    for split, cases in (("dev", CASES), ("held_out", HELD_OUT)):
        for index, (source, supported, misleading) in enumerate(cases, 1):
            for claim in supported:
                rows.append({"id": f"{split}{index}-ok-{len(rows)}", "split": split,
                             "source": source, "claim": claim, "label": "supported",
                             "category": "paraphrase"})
            for category, claim in misleading:
                rows.append({"id": f"{split}{index}-{category}-{len(rows)}", "split": split,
                             "source": source, "claim": claim, "label": "misleading",
                             "category": category})
    text = "".join(json.dumps(r) + "\n" for r in rows)
    here = Path(__file__).resolve().parent
    for out in (here / "claims.jsonl", here.parents[1] / "backend/tests/data/citation_claims.jsonl"):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    bad = sum(r["label"] == "misleading" for r in rows)
    print(f"{len(rows)} claims: {bad} misleading, {len(rows) - bad} supported")


if __name__ == "__main__":
    main()
