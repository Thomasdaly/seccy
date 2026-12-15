# Candidate bounty programs

**Status on 16 December 2026: unverified.** These are candidates, not
approved targets. The disclose.io data has no scope, automation or rate-limit
fields, so no program here has been checked against its policy. Each program
needs a policy read and an [engagement record](engagement-readiness.md) before
any testing.

## Ranking basis

Ranked by likely API surface, which is a guess from the company, not from scope
data. Safe harbor is the disclose.io summary of the program's status. Entries
from the unread part of the dataset are marked as such.

| # | Program | Platform | Policy URL | Safe harbor (disclose.io) |
|---|---|---|---|---|
| 1 | Atlassian | Bugcrowd | `bugcrowd.com/atlassian` | full |
| 2 | Atlassian Opsgenie | Bugcrowd | `bugcrowd.com/opsgenie` | full |
| 3 | Aruba Networks | Bugcrowd | `bugcrowd.com/aruba-public` | full |
| 4 | Better | Bugcrowd | `bugcrowd.com/better` | full |
| 5 | Bigbank | Bugcrowd | `bugcrowd.com/bigbank` | full |
| 6 | Automox | self-hosted | `automox.com/security/responsible-disclosure` | full |
| 7 | Bazaarvoice | self-hosted | `bazaarvoice.com/legal/vulnerability-disclosure-policy/` | full |
| 8 | Bentley | self-hosted | `bentley.com/legal/bug-bounty-report/` | full |
| 9 | Australia Post | self-hosted | `auspost.com.au/about-us/about-our-site/responsible-disclosure` | full |
| 10 | Aves Netsec | self-hosted | `avesnetsec.com/security` | full |

Entries 1-10 come from a model-generated summary of the unread part of the
dataset, so treat them as unverified. Full safe harbor, verbatim, also appears
for 18F, Accellion, Acorns, Airmap, AlwaysData, Algorand and 1Password Game.

## Check before enrolling

For each program, read its current policy and record the answers:

1. API hosts or endpoints in scope, and whether they are named.
2. Automated testing permitted, and any rate limit.
3. Whether a bounty is paid, or the program is disclosure-only.
4. Private disclosure channel and any public disclosure limits.
5. Restrictions on account creation, other users' data and data retention.

Enter confirmed scope and rate in the engagement record outside the repository.
Do not put the answers in this file.

## Sources

- [disclose.io program directory](https://disclose.io/programs)
- [disclose.io program database (raw JSON)](https://raw.githubusercontent.com/disclose/diodb/master/program-list.json)
