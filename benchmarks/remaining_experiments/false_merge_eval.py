"""Does the write check ever merge two memories that are really different, and does it notice contradictions?

A held-out set written after the rule was tuned (none of these pairs were used to choose a threshold). Cosine
distance comes from a real daemon with the installed embedding model; the shipped ``write_checks.decide`` judges.
No chat model is called.

relations:
  distinct       same sentence shape, a different subject or slot. Must be stored as new. A "duplicate" or
                 "correction" verdict here would drop or overwrite a real memory (the costly error).
  duplicate      the same fact reworded; should not be stored twice.
  update         a changed value worded as a change; should replace the old one.
  contradiction  a different value for the same slot with no wording of change ("manager is Silva" after "manager is
                 Ortega"); should at least warn (conflict) or replace (correction), never silently sit beside it as "new".

usage: python false_merge_eval.py [held-out]
"""
import json
import shutil
import sys
import uuid

import local_measure as m
import retrieval_eval as e

PAIRS = [
    # distinct: template-sharing, different facts
    ('Ana owns the billing service.', 'Ravi owns the search service.', 'distinct'),
    ('The staging database is PostgreSQL 15.', 'The analytics database is PostgreSQL 15.', 'distinct'),
    ('The user is allergic to peanuts.', 'The user is allergic to shellfish.', 'distinct'),
    ('The mobile app is written in Kotlin.', 'The backend is written in Kotlin.', 'distinct'),
    ('Standup is at 9:30 on weekdays.', 'The retro is at 9:30 on Fridays.', 'distinct'),
    ('Alice reports to Okafor.', 'Bruno reports to Okafor.', 'distinct'),
    ('The EU region runs on three nodes.', 'The US region runs on five nodes.', 'distinct'),
    ('The user prefers dark mode in the editor.', 'The user prefers dark mode in the terminal.', 'distinct'),
    ('The production deploy needs two approvals.', 'The staging deploy needs no approvals.', 'distinct'),
    ('Invoices are due within 30 days.', 'Refunds are processed within 30 days.', 'distinct'),
    ('The user speaks English and German.', 'The user speaks French and Spanish.', 'distinct'),
    ('The frontend uses React 18.', 'The docs site uses React 18.', 'distinct'),
    ('The nightly backup runs at 02:00 UTC.', 'The nightly report runs at 02:00 UTC.', 'distinct'),
    ('Lena is the on-call engineer this week.', 'Tomas is the on-call engineer next week.', 'distinct'),
    ('The user lives in Lisbon.', 'The user works for a company in Lisbon.', 'distinct'),
    ('Project Atlas uses gRPC for internal calls.', 'Project Borealis uses gRPC for internal calls.', 'distinct'),
    ('The primary cache is Redis 7.', 'The session store is Redis 7.', 'distinct'),
    ('Maria prefers meetings in the morning.', 'Pedro prefers meetings in the afternoon.', 'distinct'),
    ('The user runs 5 km every morning.', 'The user cycles 5 km to work.', 'distinct'),
    ('The Q3 budget is 40,000 euros.', 'The Q4 budget is 55,000 euros.', 'distinct'),
    ('The test suite takes 12 minutes.', 'The build takes 12 minutes.', 'distinct'),
    ('Support tickets are answered within four hours.', 'Security reports are answered within four hours.', 'distinct'),
    ('The logo is blue.', 'The error banner is red.', 'distinct'),
    ('The user has a dog named Biscuit.', 'The user has a cat named Mochi.', 'distinct'),
    ('The Berlin office closes at 18:00.', 'The Madrid office closes at 20:00.', 'distinct'),
    ('The user uses Zed for Rust projects.', 'The user uses Neovim for Python projects.', 'distinct'),
    ('The payments API is rate limited to 100 requests per second.', 'The search API is rate limited to 20 requests per second.', 'distinct'),
    ('Dana approves design changes.', 'Dana approves budget changes.', 'distinct'),
    ('The release branch is called release/2.4.', 'The hotfix branch is called hotfix/2.4.', 'distinct'),
    ('The user dislikes long meetings.', 'The user dislikes long emails.', 'distinct'),
    # duplicates
    ('The payments API is written in Go.', 'Our payments API is implemented in Go.', 'duplicate'),
    ('The user prefers short answers.', 'The user likes short, concise answers.', 'duplicate'),
    ('CI runs on GitHub Actions.', 'The CI system is GitHub Actions.', 'duplicate'),
    ('Standup is at 10:00 every morning.', 'The daily standup happens at 10:00.', 'duplicate'),
    ('The user is based in Lisbon.', 'The user lives in Lisbon.', 'duplicate'),
    ('The main customer is Northwind.', "Northwind is the company's main customer.", 'duplicate'),
    ('The user is allergic to peanuts.', 'The user has a peanut allergy.', 'duplicate'),
    ('The team has eight people.', 'There are eight people on the team.', 'duplicate'),
    # updates
    ('The database is PostgreSQL 14.', 'The database was upgraded from PostgreSQL 14 to 16.', 'update'),
    ('Standup is at 9:30.', 'Standup moved from 9:30 to 10:00.', 'update'),
    ('The team has five people.', 'The team now has seven people.', 'update'),
    ('The CI system is CircleCI.', 'The CI system changed from CircleCI to GitHub Actions.', 'update'),
    ('The user uses Neovim.', 'The user switched from Neovim to Zed.', 'update'),
    ('The office is in Berlin.', 'The office moved from Berlin to Lisbon.', 'update'),
    ('The SLA requires 99.9% uptime.', 'The SLA now requires 99.95% uptime.', 'update'),
    ('The manager is Okafor.', 'The manager is now Silva, replacing Okafor.', 'update'),
    # contradictions without wording of change
    ('The manager is Okafor.', 'The manager is Silva.', 'contradiction'),
    ('The database is PostgreSQL 14.', 'The database is PostgreSQL 16.', 'contradiction'),
    ('Standup is at 9:30.', 'Standup is at 10:00.', 'contradiction'),
    ('The team has five people.', 'The team has eight people.', 'contradiction'),
    ('The SLA requires 99.9% uptime.', 'The SLA requires 99.95% uptime.', 'contradiction'),
    ('The CI system is CircleCI.', 'The CI system is GitHub Actions.', 'contradiction'),
    ('The user uses Neovim as the editor.', 'The user uses Zed as the editor.', 'contradiction'),
    ('The office is in Berlin.', 'The office is in Lisbon.', 'contradiction'),
    ('The staging cluster has four nodes.', 'The staging cluster has six nodes.', 'contradiction'),
    ('The payments API is written in Go.', 'The payments API is written in Rust.', 'contradiction'),
    ('The user is vegetarian.', 'The user eats fish.', 'contradiction'),
    ('Reports go out on Fridays.', 'Reports go out on Mondays.', 'contradiction'),
]

# Written after the rule was adjusted to the pairs above, and not used for adjusting it: the honest estimate.
HELD_OUT = [
    ('The iOS app targets iOS 16 and later.', 'The Android app targets Android 12 and later.', 'distinct'),
    ('Clara reviews the security changes.', 'Clara reviews the marketing changes.', 'distinct'),
    ('The user keeps notes in Obsidian.', 'The user keeps recipes in Notion.', 'distinct'),
    ('The orders table is partitioned by month.', 'The events table is partitioned by month.', 'distinct'),
    ('The user drinks tea in the morning.', 'The user drinks coffee in the afternoon.', 'distinct'),
    ('Team Falcon ships every Tuesday.', 'Team Osprey ships every Tuesday.', 'distinct'),
    ('The VPN requires hardware keys.', 'The wiki requires hardware keys.', 'distinct'),
    ('The user commutes by train.', 'The user travels to conferences by train.', 'distinct'),
    ('The lab is open from 8:00 to 18:00.', 'The library is open from 9:00 to 17:00.', 'distinct'),
    ('Kofi maintains the build scripts.', 'Mira maintains the build scripts.', 'distinct'),
    ('The warehouse in Rotterdam handles electronics.', 'The warehouse in Gdansk handles furniture.', 'distinct'),
    ('The user is learning Spanish.', 'The user is teaching Spanish to a colleague.', 'distinct'),
    ('Logs are kept for 30 days.', 'Metrics are kept for 90 days.', 'distinct'),
    ('The user reads the news on the tablet.', 'The user watches films on the tablet.', 'distinct'),
    ('The French translation is reviewed by Jean.', 'The Italian translation is reviewed by Jean.', 'distinct'),
    ('Sprint planning is held on Mondays.', 'Sprint review is held on Fridays.', 'distinct'),
    ('The user wants answers in British English.', 'The user wants commit messages in British English.', 'distinct'),
    ('The billing database is encrypted at rest.', 'The backup bucket is encrypted at rest.', 'distinct'),
    ('The user trains for a marathon in October.', 'The user has a dentist appointment in October.', 'distinct'),
    ('The deploy script is written in Bash.', 'The migration tool is written in Bash.', 'distinct'),
    ('The on-call phone is a Pixel.', 'The personal phone is an iPhone.', 'distinct'),
    ('The cafeteria serves lunch at noon.', 'The cafeteria serves dinner at six.', 'distinct'),
    ('Priya leads the data platform team.', 'Priya leads the weekly architecture review.', 'distinct'),
    ('The staging URL is staging.example.com.', 'The production URL is app.example.com.', 'distinct'),
    ('The user prefers Vim keybindings.', 'The user prefers Emacs keybindings in Org mode.', 'distinct'),
    ('The user likes spicy food.', 'The user enjoys eating spicy food.', 'duplicate'),
    ('The app is deployed on Kubernetes.', 'The app runs on Kubernetes.', 'duplicate'),
    ('Maya is the product owner.', "The product owner is Maya.", 'duplicate'),
    ('The user is a night owl and works late.', 'The user works late because they are a night owl.', 'duplicate'),
    ('The database backup is stored in S3.', 'Database backups are stored in S3.', 'duplicate'),
    ('The user owns a bicycle.', 'The user has a bicycle.', 'duplicate'),
    ('The sprint length is two weeks.', 'Sprints last two weeks.', 'duplicate'),
    ('The user does not eat pork.', 'The user avoids pork.', 'duplicate'),
    ('Customer data may not leave the EU.', 'Customer data must stay in the EU.', 'duplicate'),
    ('The release cadence is monthly.', 'The release cadence changed from monthly to weekly.', 'update'),
    ('The user is learning Spanish.', 'The user switched from learning Spanish to learning Portuguese.', 'update'),
    ('The cache TTL is 60 seconds.', 'The cache TTL is now 300 seconds.', 'update'),
    ('The project lead is Amir.', 'The project lead is now Chen, replacing Amir.', 'update'),
    ('The server runs Ubuntu 20.04.', 'The server was upgraded from Ubuntu 20.04 to 24.04.', 'update'),
    ('Lunch is at 12:00.', 'Lunch moved from 12:00 to 13:00.', 'update'),
    ('The project lead is Amir.', 'The project lead is Chen.', 'contradiction'),
    ('The cache TTL is 60 seconds.', 'The cache TTL is 300 seconds.', 'contradiction'),
    ('Lunch is at 12:00.', 'Lunch is at 13:00.', 'contradiction'),
    ('The server runs Ubuntu 20.04.', 'The server runs Ubuntu 24.04.', 'contradiction'),
    ('The release cadence is monthly.', 'The release cadence is weekly.', 'contradiction'),
    ('The user lives in Oslo.', 'The user lives in Bergen.', 'contradiction'),
    ('The pipeline timeout is 20 minutes.', 'The pipeline timeout is 45 minutes.', 'contradiction'),
    ('The user drives a Volvo.', 'The user drives a Toyota.', 'contradiction'),
]
WANT = {'distinct': ('new',), 'duplicate': ('duplicate',), 'update': ('correction',),
        'contradiction': ('conflict', 'correction')}


def main(pairs=None, name='false-merge-eval'):
    import sys
    sys.path.insert(0, str(m.ROOT / 'memd' / 'clients' / 'python'))
    import write_checks
    folder = m.WORK / ('fm-' + uuid.uuid4().hex[:6])
    folder.mkdir(parents=True)
    daemon = e.start('fp32', folder)
    rows = []
    try:
        with daemon.client() as client:
            for stored, new, relation in (pairs or PAIRS):
                for other in client.inventory(e.SCOPE):
                    client.delete_memory(other['id'])
                client.store({'content': stored, 'kind': 'semantic', **e.SCOPE})
                hit = client.retrieve(new, k=1, scope=e.SCOPE, mode='vector')[0]
                distance = round(hit['entry']['vector_distance'], 3)
                rows.append({'stored': stored, 'new': new, 'relation': relation, 'distance': distance,
                             'verdict': write_checks.decide(stored, new, distance)})
    finally:
        daemon.stop()
        shutil.rmtree(folder, ignore_errors=True)
    for relation, want in WANT.items():
        group = [r for r in rows if r['relation'] == relation]
        right = [r for r in group if r['verdict'] in want]
        counts = {}
        for r in group:
            counts[r['verdict']] = counts.get(r['verdict'], 0) + 1
        print(f"{relation:14s} {len(right)}/{len(group)} as wanted {want}; verdicts {counts}")
    merged = [r for r in rows if r['relation'] == 'distinct' and r['verdict'] in ('duplicate', 'correction')]
    print(f'\nfalse merges (a different fact lost): {len(merged)}/{sum(r["relation"] == "distinct" for r in rows)}')
    for r in merged:
        print(f"  {r['verdict']} d={r['distance']}: {r['stored']} -> {r['new']}")
    print('\nmissed:')
    for r in rows:
        if r['relation'] != 'distinct' and r['verdict'] not in WANT[r['relation']]:
            print(f"  {r['relation']} judged {r['verdict']} d={r['distance']}: {r['stored']} -> {r['new']}")
    (m.OUT / f'{name}.json').write_text(json.dumps(rows, indent=1), encoding='utf-8')


if __name__ == '__main__':
    if sys.argv[1:] == ['held-out']:
        main(HELD_OUT, 'false-merge-held-out')
    else:
        main()
