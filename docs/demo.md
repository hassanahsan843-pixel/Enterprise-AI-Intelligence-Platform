# Demo script (about 10 minutes, on a laptop)

Before: `docker compose up -d --build --wait`, `docker compose run --rm seed`, Ollama running.
Company `acme`; password is `SEED_PASSWORD`. Administrators must enroll an authenticator once,
so do that before presenting.

1. As `knowledge@acme.example`, upload two versions of a leave policy on **Documents** (say 22
   and 25 days) and watch them become published.
2. As the same user, share them with the whole company.
3. As `hr.employee@acme.example`, **Search** "annual leave": ranked passages with sources.
4. **Chat**: "How many days of annual leave do I get?" Open the citation.
5. Ask "What is the bonus policy?": it declines instead of guessing.
6. Sign in as a `globex` user and repeat step 3: nothing from Acme appears.
7. Back as the employee, **Tasks**: compare the two policies and download the Word report.
8. Start the comparison again "for sharing outside the company"; approve it as the admin.
9. As `auditor@acme.example`, open the audit log and find the chat, export and approval.
10. As the admin, show usage on the overview page and `http://localhost:8000/metrics`.

This script has not been rehearsed end to end.
