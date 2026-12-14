"""Generate a labelled set of company documents for the type classifier.

    python ml/training/doctype/generate.py      # writes ml/datasets/doctype/{train,val,test}.jsonl

Eight types, each written in three styles ("families": formal, terse, conversational, ...).
Train, validation and test_seen use families 0 and 1 (test_seen: new documents in known
styles). **test uses family 2 only**, a style the model has never seen, so its score measures
generalisation rather than memorised templates.
Documents mix in sentences of other types, shared boilerplate, random names and numbers, and
most titles are uninformative ("Scan 0042", "Untitled"), as real uploads often are.

This is synthetic data written by the developer. It shows the method works and how it
compares with the title rules; it does not show accuracy on a real company's documents.
"""

import json
import random
from pathlib import Path

SEED = 20261213
OUT = Path(__file__).resolve().parents[2] / "datasets" / "doctype"

TYPES: dict[str, list[list[str]]] = {
    "policy": [
        ["This policy applies to all employees and contractors.", "Employees must comply with this policy at all times.",
         "Exceptions require written approval from the policy owner.", "Violations may lead to disciplinary action.",
         "The policy is reviewed every year by the compliance team.", "Eligibility is described in section two."],
        ["Scope: everyone on payroll.", "Rule: staff shall not share credentials.", "Owner: Human Resources.",
         "Non-compliance is reported to the line manager.", "Effective date and review cycle are listed below.",
         "Entitlements accrue monthly."],
        ["We expect every team member to follow these rules.", "If you are unsure whether something is allowed, ask your manager first.",
         "Breaking these rules can have consequences for your employment.", "We update these guidelines when the law changes.",
         "You are entitled to the benefits listed here once probation ends.", "Our commitment is to treat everyone fairly."],
    ],
    "procedure": [
        ["Step 1: open a ticket in the service desk.", "Step 2: attach the completed checklist.",
         "Step 3: the reviewer approves or returns the request.", "The requester is responsible for each step.",
         "If a step fails, escalate to the team lead.", "Record the outcome in the log."],
        ["1. Power off the device.", "2. Disconnect the cable.", "3. Verify the indicator light is off.",
         "Escalation: on-call engineer.", "Checklist must be signed.", "Repeat the test after replacement."],
        ["First, make sure you have the form ready before you start.", "Then walk through each item on the checklist with your buddy.",
         "Once that is done, hand it to the person on duty to sign off.", "If anything goes wrong along the way, call the help line.",
         "Finally, write down what you did so the next shift knows.", "Do these steps in this order every time."],
    ],
    "invoice": [
        ["Invoice number INV-{n}.", "Bill to: {company}.", "Subtotal: {money}.", "Tax: {money}.",
         "Amount due: {money}.", "Payment terms: net 30 days from the invoice date."],
        ["Qty 3 x consulting hours.", "Unit price {money}.", "Total payable {money}.", "Remit to account ending {n}.",
         "Due date {date}.", "Late payment fee applies."],
        ["Thanks for your business! Here is what you owe for last month.", "We charged you for the items listed below, plus tax.",
         "Please pay the balance by the date shown so we can keep your account in good standing.",
         "You can pay by bank transfer to the account we sent before.", "The total including tax comes to {money}.",
         "Let us know if any line looks wrong before you pay."],
    ],
    "contract": [
        ["This Agreement is made between {company} and {company2}, hereinafter the Parties.",
         "The term of this Agreement begins on the effective date.", "Either Party may terminate with thirty days written notice.",
         "This Agreement is governed by the laws of the jurisdiction stated below.", "Each Party shall indemnify the other against third party claims.",
         "Confidential information shall not be disclosed."],
        ["Parties: Supplier and Customer.", "Term: 24 months.", "Termination: material breach.", "Liability cap: fees paid.",
         "Governing law: as stated.", "Signatures of authorised representatives follow."],
        ["Both companies agree to the terms set out in this document.", "Neither side may walk away without giving a month's notice in writing.",
         "If one side causes a loss to the other through a third party claim, it covers that loss.",
         "Anything secret that one side learns stays secret, even after the deal ends.", "Disputes go to the courts named at the end.",
         "By signing, each side accepts these obligations."],
    ],
    "meeting_notes": [
        ["Attendees: {name}, {name2} and {name3}.", "Agenda: budget, hiring, roadmap.", "Discussion: the team reviewed last quarter.",
         "Action items: {name} to send the draft by Friday.", "Decisions: the launch moves to next month.", "Next meeting: {date}."],
        ["Present: {name}, {name2}.", "Apologies: {name3}.", "AI: update the tracker.", "Minutes approved.",
         "AOB: none.", "Meeting closed at 11:00."],
        ["We got together to talk about where the project stands.", "{name} walked us through the numbers and everyone chipped in.",
         "We agreed to push the release back a little.", "{name2} will follow up with the vendor this week.",
         "Next time we meet we will look at the hiring plan.", "Thanks everyone for joining."],
    ],
    "report": [
        ["Executive summary: revenue grew in the quarter.", "Findings: costs rose faster than planned.",
         "Analysis of regional results is in section three.", "Recommendations: reduce discretionary spending.",
         "Methodology: data from the finance system.", "Results are compared with the previous year."],
        ["KPI: churn {pct}.", "Q3 results vs target.", "Variance explained by seasonality.", "Chart 2: monthly trend.",
         "Key risks listed.", "Outlook: stable."],
        ["Here is how the last quarter went.", "Overall we did better than expected, though costs crept up.",
         "Looking region by region, the north stood out.", "Our advice is to hold back on new spending for now.",
         "The numbers come straight from the finance system.", "Compared with a year ago, the trend is clearly upward."],
    ],
    "payroll": [
        ["Employee ID {n}.", "Pay period: {date} to {date2}.", "Gross pay: {money}.", "Income tax withheld: {money}.",
         "Deductions: pension and health insurance.", "Net pay: {money}."],
        ["Basic {money}.", "Overtime {money}.", "Allowances {money}.", "Tax {money}.", "Net {money}.", "Bank transfer on {date}."],
        ["This slip shows what you earned this month and what was taken off.", "Your salary before tax was {money}.",
         "We held back income tax and your pension contribution.", "What lands in your bank account is {money}.",
         "Your employee number is shown at the top.", "Ask payroll if any amount looks wrong."],
    ],
    "memo": [
        ["To: all staff.", "From: {name}, Operations.", "Subject: office closure.", "Please note the office closes early on Friday.",
         "This change is effective immediately.", "Thank you for your cooperation."],
        ["TO: managers", "FROM: CFO", "RE: travel freeze", "Effective now.", "Questions to finance.", "Reminder: approvals needed."],
        ["Quick note for everyone in the building.", "Just a heads up that the car park will be closed next week.",
         "This starts right away, so plan ahead.", "If this causes you a problem, drop {name} a line.",
         "Sorry for the short notice.", "Thanks for bearing with us."],
    ],
}
BOILERPLATE = [
    "This document is internal.", "Do not forward outside the company.", "Page 1 of 2.",
    "Prepared by the operations team.", "Version 1.2.", "For questions contact the help desk.",
    "Printed copies are uncontrolled.", "Confidential.",
]
NAMES = ["Aisha Khan", "Bilal Ahmed", "Chen Wei", "Dana Novak", "Elif Sahin", "Farah Malik", "Goran Ilic", "Hana Sato"]
COMPANIES = ["Acme Ltd", "Globex Corp", "Initech", "Umbrella Trading", "Stark Supplies", "Wayne Logistics"]
TITLES = ["Scan {n}", "Untitled", "Document {n}", "IMG_{n}", "Upload {date}", "New document", "Copy of file {n}", "Notes {n}"]
HINTS = {  # a title that names the type, used for a minority of documents
    "policy": "Leave policy", "procedure": "Onboarding procedure", "invoice": "Invoice {n}",
    "contract": "Service agreement", "meeting_notes": "Team meeting minutes", "report": "Quarterly report",
    "payroll": "Payslip {date}", "memo": "Memo to staff",
}  # fmt: skip


def fill(text: str, rng: random.Random) -> str:
    return text.format(
        n=rng.randint(1000, 99999),
        name=rng.choice(NAMES), name2=rng.choice(NAMES), name3=rng.choice(NAMES),
        company=rng.choice(COMPANIES), company2=rng.choice(COMPANIES),
        money=f"{rng.randint(10, 99999):,}.{rng.randint(0, 99):02} USD",
        date=f"2026-{rng.randint(1, 12):02}-{rng.randint(1, 28):02}",
        date2=f"2026-{rng.randint(1, 12):02}-{rng.randint(1, 28):02}",
        pct=f"{rng.randint(1, 30)}%",
    )  # fmt: skip


def document(kind: str, family: int, rng: random.Random) -> dict[str, str]:
    own = TYPES[kind][family]
    sentences = rng.sample(own, rng.randint(3, len(own)))
    others = [k for k in TYPES if k != kind]
    for _ in range(rng.choice((0, 1, 1, 2))):  # a stray sentence of another type
        sentences.insert(rng.randrange(len(sentences) + 1), rng.choice(TYPES[rng.choice(others)][family]))
    sentences += rng.sample(BOILERPLATE, rng.randint(0, 3))
    title = HINTS[kind] if rng.random() < 0.25 else rng.choice(TITLES)
    return {"label": kind, "family": str(family), "title": fill(title, rng),
            "body": " ".join(fill(s, rng) for s in sentences)}  # fmt: skip


def main() -> None:
    rng = random.Random(SEED)
    OUT.mkdir(parents=True, exist_ok=True)
    splits: dict[str, list[dict[str, str]]] = {"train": [], "val": [], "test_seen": [], "test": []}
    for kind in TYPES:
        for _ in range(200):
            family = rng.choice((0, 1))
            splits["train" if rng.random() < 0.8 else "val"].append(document(kind, family, rng))
        splits["test_seen"] += [document(kind, rng.choice((0, 1)), rng) for _ in range(60)]
        splits["test"] += [document(kind, 2, rng) for _ in range(60)]
    for name, rows in splits.items():
        rng.shuffle(rows)
        with (OUT / f"{name}.jsonl").open("w", encoding="utf-8") as out:
            out.writelines(json.dumps(r) + "\n" for r in rows)
        print(f"{name}: {len(rows)} documents")


if __name__ == "__main__":
    main()
