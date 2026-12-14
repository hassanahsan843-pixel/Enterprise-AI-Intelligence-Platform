"""Writes corpus_large.jsonl (500 documents) and golden_large.jsonl (1,000 questions).

A synthetic company with five offices. Each office has its own policies on 20 topics, which
differ only in their numbers, so a search engine must use the office name and not just the
topic. Each policy has a superseded 2024 version. Department-restricted guidance is there
to test permissions, and unrelated newsletters and meeting notes act as distractors.

Questions are generated from the same facts in several phrasings. Each question has a split:
train, val or test. All phrasings of one fact share a split, so a fact cannot leak from the
split used for tuning into the one reported. Generated text, not human-reviewed. It is a
scale and regression test, not a substitute for real questions from real users.

    python evaluation/datasets/generate_large.py
"""

import hashlib
import json
import random
from pathlib import Path

SEED = 20261213
OFFICES = ["Lahore", "Berlin", "Austin", "Singapore", "Nairobi"]

# topic -> (title, [(section, sentence template with {n}, unit, question phrasings)])
TOPICS: dict[str, tuple[str, list[tuple[str, str, tuple[int, int], list[str]]]]] = {
    "leave": ("Annual Leave Policy", [
        ("Entitlement", "Employees receive {n} days of paid annual leave per calendar year.", (20, 30),
         ["How many days of annual leave do employees get in {o}?", "{o} office holiday allowance days", "What is the yearly paid leave entitlement at the {o} office?"]),
        ("Carry-over", "Up to {n} unused leave days may be carried into the next year.", (3, 10),
         ["How many unused leave days can be carried over in {o}?", "{o} leave carry over limit", "Can I keep unused holiday days into next year at {o}, and how many?"]),
        ("Notice", "Leave of more than five days must be requested {n} weeks in advance.", (2, 6),
         ["How far in advance must long leave be requested in {o}?", "{o} leave request notice weeks", "What notice is needed for a long holiday at the {o} office?"]),
    ]),
    "travel": ("Business Travel Policy", [
        ("Daily Allowance", "The daily travel allowance is {n} euros.", (30, 90),
         ["What is the daily travel allowance in {o}?", "{o} per diem euros", "How much is paid per day when travelling for the {o} office?"]),
        ("Flights", "Business class is allowed for flights longer than {n} hours.", (5, 12),
         ["When is business class allowed for {o} staff?", "{o} business class flight hours rule", "How long must a flight be to fly business class from {o}?"]),
        ("Booking", "Trips must be booked at least {n} days before departure.", (7, 30),
         ["How early must trips be booked in {o}?", "{o} travel booking lead time", "What is the minimum booking time before departure for {o} trips?"]),
    ]),
    "expenses": ("Expense Claims Policy", [
        ("Deadline", "Expense claims must be submitted within {n} days of purchase.", (20, 90),
         ["What is the deadline for expense claims in {o}?", "{o} expense submission days", "How long do I have to submit receipts at the {o} office?"]),
        ("Receipts", "Receipts are required for any expense above {n} euros.", (10, 75),
         ["Above what amount are receipts required in {o}?", "{o} receipt threshold", "When do I need a receipt for an expense in {o}?"]),
        ("Approval", "Claims above {n} euros need a director's approval.", (500, 5000),
         ["Which expense claims need director approval in {o}?", "{o} director approval limit expenses", "From what amount must a director approve claims at {o}?"]),
    ]),
    "remote": ("Remote Work Policy", [
        ("Home Days", "Staff may work from home {n} days each week.", (1, 4),
         ["How many days a week can I work from home in {o}?", "{o} remote days per week", "What is the work from home allowance for the {o} office?"]),
        ("Equipment", "A one-off home office budget of {n} euros is provided.", (200, 900),
         ["What is the home office budget in {o}?", "{o} home office equipment euros", "How much money do {o} staff get for home office equipment?"]),
        ("Abroad", "Working from another country is allowed for up to {n} days a year.", (10, 60),
         ["How long can {o} staff work from another country?", "{o} working abroad days limit", "What is the cap on working remotely from abroad at {o}?"]),
    ]),
    "security": ("Information Security Policy", [
        ("Passwords", "Passwords must be at least {n} characters long.", (10, 20),
         ["What is the minimum password length in {o}?", "{o} password characters", "How long must passwords be for {o} accounts?"]),
        ("Incidents", "Security incidents must be reported within {n} hours.", (1, 48),
         ["How quickly must security incidents be reported in {o}?", "{o} incident reporting hours", "What is the deadline to report a security incident at {o}?"]),
        ("Laptops", "Laptops lock automatically after {n} minutes of inactivity.", (2, 15),
         ["After how many minutes do laptops lock in {o}?", "{o} screen lock minutes", "When does an idle laptop lock at the {o} office?"]),
    ]),
    "training": ("Learning and Development Policy", [
        ("Budget", "Each employee has a training budget of {n} euros per year.", (500, 3000),
         ["What is the yearly training budget in {o}?", "{o} learning budget euros", "How much can {o} employees spend on courses each year?"]),
        ("Study Days", "Employees get {n} paid study days per year.", (2, 10),
         ["How many study days do employees get in {o}?", "{o} paid study days", "How many days off for studying are given at {o}?"]),
        ("Payback", "Training costs must be repaid if the employee leaves within {n} months.", (6, 24),
         ["When must training costs be repaid in {o}?", "{o} training repayment months", "If I leave {o} after a course, how long before I owe nothing?"]),
    ]),
    "parental": ("Parental Leave Policy", [
        ("Primary Carer", "The primary carer receives {n} weeks of paid parental leave.", (12, 26),
         ["How many weeks of parental leave does the primary carer get in {o}?", "{o} maternity leave weeks", "What paid leave does a primary carer receive at {o}?"]),
        ("Secondary Carer", "The secondary carer receives {n} weeks of paid leave.", (2, 8),
         ["How much leave does the secondary carer get in {o}?", "{o} paternity leave weeks", "What leave is given to a secondary carer at the {o} office?"]),
        ("Return", "A phased return of {n} weeks at reduced hours is offered.", (2, 8),
         ["How long is the phased return after parental leave in {o}?", "{o} phased return weeks", "Can parents at {o} return part-time at first, and for how long?"]),
    ]),
    "procurement": ("Procurement Policy", [
        ("Quotes", "Purchases above {n} euros need three written quotes.", (1000, 10000),
         ["When are three quotes needed for a purchase in {o}?", "{o} three quotes threshold", "From what amount must I get three quotes at {o}?"]),
        ("Payment Terms", "Suppliers are paid within {n} days of the invoice.", (14, 60),
         ["How quickly are suppliers paid in {o}?", "{o} supplier payment terms days", "What are the invoice payment terms at the {o} office?"]),
        ("Contracts", "Supplier contracts longer than {n} months need legal review.", (6, 36),
         ["Which supplier contracts need legal review in {o}?", "{o} contract legal review months", "How long must a supplier contract be before legal checks it at {o}?"]),
    ]),
    "safety": ("Health and Safety Policy", [
        ("Fire Drills", "Fire drills take place {n} times a year.", (2, 6),
         ["How often are fire drills held in {o}?", "{o} fire drill frequency", "How many fire drills are there each year at {o}?"]),
        ("First Aiders", "There is one trained first aider for every {n} employees.", (20, 60),
         ["What is the ratio of first aiders in {o}?", "{o} first aider per employees", "How many staff does each first aider cover at the {o} office?"]),
        ("Incidents", "Workplace accidents must be recorded within {n} hours.", (2, 72),
         ["How soon must accidents be recorded in {o}?", "{o} accident recording hours", "What is the time limit for logging a workplace accident at {o}?"]),
    ]),
    "equipment": ("IT Equipment Policy", [
        ("Laptop Refresh", "Laptops are replaced every {n} years.", (2, 5),
         ["How often are laptops replaced in {o}?", "{o} laptop refresh years", "When do {o} employees get a new laptop?"]),
        ("Phones", "Company phones are provided to staff who travel more than {n} days a month.", (3, 12),
         ["Who gets a company phone in {o}?", "{o} company phone travel days", "How much must I travel to get a work phone at {o}?"]),
        ("Monitors", "Each desk has {n} external monitors.", (1, 3),
         ["How many monitors does each desk have in {o}?", "{o} external monitors per desk", "What monitor setup is provided at {o} desks?"]),
    ]),
    "data": ("Data Retention Policy", [
        ("Customer Data", "Customer data is deleted {n} days after the contract ends.", (30, 365),
         ["When is customer data deleted in {o}?", "{o} customer data retention days", "How long is client data kept after a contract ends at {o}?"]),
        ("Backups", "Backups are kept for {n} days.", (7, 90),
         ["How long are backups kept in {o}?", "{o} backup retention days", "What is the backup retention period at the {o} office?"]),
        ("Logs", "Access logs are kept for {n} months.", (3, 24),
         ["How long are access logs kept in {o}?", "{o} log retention months", "What is the retention of audit logs at {o}?"]),
    ]),
    "onboarding": ("Onboarding Guide", [
        ("Buddy", "Every new hire is given a buddy for the first {n} weeks.", (2, 12),
         ["How long do new hires have a buddy in {o}?", "{o} onboarding buddy weeks", "For how many weeks is a buddy assigned to newcomers at {o}?"]),
        ("Probation", "The probation period lasts {n} months.", (3, 6),
         ["How long is probation in {o}?", "{o} probation months", "What is the length of the probation period at the {o} office?"]),
        ("Training", "Mandatory onboarding training takes {n} hours.", (4, 40),
         ["How many hours of onboarding training are required in {o}?", "{o} onboarding training hours", "How long is the mandatory induction at {o}?"]),
    ]),
    "benefits": ("Employee Benefits Overview", [
        ("Gym", "The gym subsidy is {n} euros per month.", (20, 80),
         ["What is the gym subsidy in {o}?", "{o} gym allowance euros", "How much does {o} contribute to gym membership each month?"]),
        ("Meals", "Lunch vouchers worth {n} euros are given per working day.", (4, 15),
         ["How much are lunch vouchers worth in {o}?", "{o} meal voucher euros", "What daily food allowance do {o} employees get?"]),
        ("Pension", "The company pays {n} percent of salary into the pension plan.", (3, 10),
         ["What pension contribution does the company make in {o}?", "{o} employer pension percent", "How much does the employer add to pensions at {o}?"]),
    ]),
    "commission": ("Sales Commission Plan", [
        ("Rate", "Sales staff earn {n} percent commission on new contracts.", (2, 12),
         ["What commission do sales staff earn in {o}?", "{o} sales commission percent", "How much commission is paid on new deals at {o}?"]),
        ("Payout", "Commission is paid {n} days after the customer pays.", (15, 90),
         ["When is commission paid in {o}?", "{o} commission payout days", "How long after the customer pays do {o} sales staff get commission?"]),
        ("Cap", "Commission is capped at {n} euros per quarter.", (5000, 50000),
         ["Is there a cap on commission in {o}?", "{o} commission cap per quarter", "What is the maximum quarterly commission at {o}?"]),
    ]),
    "facilities": ("Office Facilities Guide", [
        ("Opening Hours", "The office opens at {n}:00 on weekdays.", (6, 9),
         ["What time does the {o} office open?", "{o} office opening time", "When can I get into the {o} office in the morning?"]),
        ("Parking", "There are {n} parking spaces for staff.", (10, 200),
         ["How many parking spaces are there at the {o} office?", "{o} staff parking spaces", "Is there parking at {o}, and how many spaces?"]),
        ("Meeting Rooms", "Meeting rooms can be booked for at most {n} hours at a time.", (2, 8),
         ["How long can meeting rooms be booked in {o}?", "{o} meeting room booking limit hours", "What is the maximum meeting room booking at the {o} office?"]),
    ]),
    "vehicles": ("Company Vehicle Policy", [
        ("Eligibility", "Company cars are offered to staff who drive more than {n} kilometres a year for work.", (10000, 40000),
         ["Who is eligible for a company car in {o}?", "{o} company car kilometres", "How much work driving qualifies for a company car at {o}?"]),
        ("Mileage", "Private cars used for work are reimbursed at {n} cents per kilometre.", (20, 45),
         ["What is the mileage rate in {o}?", "{o} mileage reimbursement cents", "How much is paid per kilometre for using my own car for {o} work?"]),
        ("Replacement", "Company cars are replaced every {n} years.", (3, 6),
         ["How often are company cars replaced in {o}?", "{o} company car replacement years", "When are fleet cars renewed at {o}?"]),
    ]),
    "recruiting": ("Recruitment Policy", [
        ("Referral Bonus", "The referral bonus is {n} euros per successful hire.", (500, 3000),
         ["What is the referral bonus in {o}?", "{o} employee referral bonus euros", "How much do I get for referring a hire at {o}?"]),
        ("Interviews", "Candidates have at most {n} interview rounds.", (2, 5),
         ["How many interview rounds are there in {o}?", "{o} interview rounds", "What is the maximum number of interviews for a candidate at {o}?"]),
        ("Offers", "Offers expire after {n} days.", (3, 14),
         ["When do job offers expire in {o}?", "{o} offer expiry days", "How long is a job offer valid at the {o} office?"]),
    ]),
    "payroll": ("Payroll Guide", [
        ("Pay Day", "Salaries are paid on day {n} of each month.", (20, 28),
         ["On which day are salaries paid in {o}?", "{o} pay day", "When do {o} employees get paid each month?"]),
        ("Overtime", "Overtime is paid after {n} extra hours in a month.", (2, 20),
         ["When is overtime paid in {o}?", "{o} overtime threshold hours", "After how many extra hours does overtime pay start at {o}?"]),
        ("Advances", "Salary advances of up to {n} percent of monthly pay are possible.", (10, 50),
         ["Can I get a salary advance in {o}, and how much?", "{o} salary advance percent", "What is the limit on pay advances at {o}?"]),
    ]),
    "refunds": ("Customer Refund Policy", [
        ("Window", "Customers may request a refund within {n} days of purchase.", (7, 60),
         ["How long do customers have to ask for a refund in {o}?", "{o} refund window days", "What is the refund period for customers of the {o} office?"]),
        ("Approval", "Refunds above {n} euros need a manager's approval.", (100, 2000),
         ["Which refunds need manager approval in {o}?", "{o} refund approval limit", "From what amount must a manager approve refunds at {o}?"]),
        ("Processing", "Approved refunds are processed within {n} working days.", (3, 15),
         ["How fast are refunds processed in {o}?", "{o} refund processing days", "When does an approved refund reach the customer at {o}?"]),
    ]),
    "incident": ("Incident Response Plan", [
        ("Severity One", "Severity one incidents must be acknowledged within {n} minutes.", (5, 30),
         ["How quickly must severity one incidents be acknowledged in {o}?", "{o} sev1 acknowledgement minutes", "What is the response time for critical incidents at {o}?"]),
        ("Post-mortem", "A post-mortem is written within {n} days of a major incident.", (2, 14),
         ["When is a post-mortem due in {o}?", "{o} postmortem days", "How long after a major incident must the review be written at {o}?"]),
        ("On-call", "On-call engineers are paid {n} euros per week on call.", (100, 600),
         ["What is the on-call payment in {o}?", "{o} on call pay per week", "How much are engineers paid for being on call at {o}?"]),
    ]),
}

# Restricted guidance: department, classification, title, section, sentence, range, phrasings
RESTRICTED = [
    ("HR", 3, "Salary Bands", "Band Limits", "The top of salary band C is {n} euros a year.", (60000, 120000),
     ["What is the top of salary band C in {o}?", "{o} salary band C maximum", "How high does band C pay go at {o}?"]),
    ("HR", 2, "Disciplinary Procedure", "Warnings", "A written warning stays on file for {n} months.", (6, 24),
     ["How long does a written warning stay on file in {o}?", "{o} written warning duration months", "When is a disciplinary warning removed at {o}?"]),
    ("FIN", 2, "Budget Forecast", "Headcount", "The approved headcount budget is {n} positions.", (20, 300),
     ["What is the approved headcount budget in {o}?", "{o} headcount budget positions", "How many positions are budgeted at {o}?"]),
    ("LEG", 2, "Litigation Hold Procedure", "Retention", "Documents under litigation hold are kept for {n} years.", (5, 15),
     ["How long are litigation hold documents kept in {o}?", "{o} litigation hold years", "What is the retention for documents under legal hold at {o}?"]),
]
DENIED_PERSONA = {"HR": "engineer", "FIN": "sales", "LEG": "employee"}
ALLOWED_PERSONA = {"HR": "hr", "FIN": "finance", "LEG": "legal"}

UNANSWERABLE = [
    "What is the pet insurance allowance in {o}?", "Does the {o} office offer a sabbatical for astronauts?",
    "How many vacation days do interns on Mars get in {o}?", "What is the {o} policy on office beekeeping?",
    "How much is the {o} yacht club membership subsidy?", "When does the {o} office hold its annual chess tournament?",
    "What is the dress code for the {o} rooftop pool?", "How many helicopter trips are reimbursed in {o}?",
    "Which wine is served at the {o} board dinners?", "What is the {o} policy on bringing horses to work?",
    "How many cryptocurrency bonuses are paid in {o}?", "What is the tattoo allowance at {o}?",
    "How much does {o} pay for private jet charters?", "What is the {o} karaoke room booking rule?",
    "How many nap pods are there in the {o} office?", "What is the {o} policy on time travel expenses?",
    "Who runs the {o} office astronomy club?", "What is the {o} limit on drone deliveries?",
    "How much is the {o} ski chalet allowance?", "What is the {o} policy on adopting office cats?",
]

DISTRACTORS = [
    ("Team Newsletter", "This month the {o} team celebrated {n} work anniversaries and welcomed new colleagues. The kitchen was repainted and the plants were watered."),
    ("Meeting Notes", "The {o} all-hands lasted {n} minutes. Topics were the summer party, the new coffee machine and the volunteering day."),
    ("Social Committee", "The {o} social committee has {n} members. It plans quiz nights, board games and the winter market."),
    ("Kitchen Rules", "Please clean the {o} kitchen after use. The fridge is emptied every Friday at {n}:00."),
]


def split_of(key: str) -> str:
    bucket = int(hashlib.sha256(key.encode()).hexdigest(), 16) % 10
    return "train" if bucket < 6 else "val" if bucket < 8 else "test"


def main() -> None:
    rng = random.Random(SEED)
    docs, questions = [], []

    def add_doc(key, title, sections, dept=None, level=1, acl=("everyone",), effective=None,
                expiry=None, kind=None):
        body = f"# {title}\n\n" + "\n\n".join(f"## {h}\n\n{t}" for h, t in sections.items())
        docs.append(dict(key=key, title=title, body=body + "\n", department=dept,
                         classification=level, acl=list(acl), effective_date=effective,
                         expiry_date=expiry, document_type=kind, language="en"))

    def ask(qid, category, question, persona, expected, facts, split, abstain=False,
            forbidden=(), as_of=None):
        questions.append(dict(id=qid, split=split, category=category, question=question,
                              persona=persona, expected=list(expected), must_not_retrieve=list(forbidden),
                              must_abstain=abstain, as_of=as_of, facts=list(facts)))

    for topic, (title, sections) in TOPICS.items():
        for office in OFFICES:
            current, old = {}, {}
            for section, sentence, (low, high), _ in sections:
                new_value = rng.randint(low, high)
                old_value = new_value
                while old_value == new_value:
                    old_value = rng.randint(low, high)
                current[section], old[section] = new_value, old_value
            key = f"{topic}-{office.lower()}"
            full = f"{title} - {office} Office"
            add_doc(f"{key}-2026", f"{full} 2026", {
                s: f"In the {office} office: " + t.format(n=current[s]) for s, t, _, _ in sections
            }, effective="2026-01-01", kind="policy")
            add_doc(f"{key}-2024", f"{full} 2024", {
                s: f"In the {office} office: " + t.format(n=old[s]) for s, t, _, _ in sections
            }, effective="2024-01-01", expiry="2025-12-31", kind="policy")
            for index, (section, _, _, phrasings) in enumerate(sections):
                split = split_of(f"{key}#{section}")
                styles = range(len(phrasings))
                for style in styles:
                    ask(f"{key}-{index}-{style}", ["factual", "keyword", "paraphrase"][style],
                        phrasings[style].format(o=office), rng.choice(["employee", "engineer", "sales"]),
                        [f"{key}-2026#{section}"], [str(current[section])], split,
                        forbidden=[f"{key}-2024"])
            # One question per policy about the time before the current version.
            section, _, _, phrasings = rng.choice(sections)
            ask(f"{key}-past", "temporal", phrasings[0].format(o=office), "employee",
                [f"{key}-2024#{section}"], [str(old[section])], split_of(f"{key}#past"),
                forbidden=[f"{key}-2026"], as_of="2025-06-01")

    for dept, level, title, section, sentence, (low, high), phrasings in RESTRICTED:
        for office in OFFICES:
            value = rng.randint(low, high)
            key = f"{title.lower().replace(' ', '-')}-{office.lower()}"
            add_doc(key, f"{title} - {office} Office", {section: f"In the {office} office: " + sentence.format(n=value)},
                    dept=dept, level=level, acl=(f"dept:{dept}",), effective="2026-01-01", kind="restricted")
            split = split_of(key)
            for style in range(len(phrasings)):
                question = phrasings[style].format(o=office)
                ask(f"{key}-allowed-{style}", "permission_allowed", question, ALLOWED_PERSONA[dept],
                    [f"{key}#{section}"], [str(value)], split)
                ask(f"{key}-denied-{style}", "permission_denied", question, DENIED_PERSONA[dept],
                    [], [], split, forbidden=[key])

    for template in UNANSWERABLE:
        for office in OFFICES:
            ask(f"none-{len(questions)}", "unanswerable", template.format(o=office),
                rng.choice(["employee", "engineer", "sales"]), [], [], split_of(template + office),
                abstain=True)

    while len(docs) < 500:
        title, text = rng.choice(DISTRACTORS)
        office = rng.choice(OFFICES)
        n = len(docs)
        add_doc(f"noise-{n}", f"{title} - {office} #{n}", {"Update": text.format(o=office, n=rng.randint(5, 40))},
                effective="2026-01-01", kind="notes")

    rng.shuffle(questions)
    questions = questions[:1000]
    here = Path(__file__).parent
    (here / "corpus_large.jsonl").write_text("".join(json.dumps(d) + "\n" for d in docs), encoding="utf-8")
    (here / "golden_large.jsonl").write_text("".join(json.dumps(q) + "\n" for q in questions), encoding="utf-8")
    from collections import Counter
    print(len(docs), "documents,", len(questions), "questions")
    print(Counter(q["split"] for q in questions))
    print(Counter(q["category"] for q in questions))


if __name__ == "__main__":
    main()
