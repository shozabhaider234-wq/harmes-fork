"""How far apart are a stored fact and a new one that repeats it, replaces it, or only relates to it?

Pairs are hand-written across several domains (none from the extraction benchmark's conversations D-F). Cosine
distance comes from a real daemon with the installed embedding model. No chat model is called.

usage: python similarity_eval.py
"""
import json
import shutil
import statistics
import uuid

import local_measure as m
import retrieval_eval as e

# (stored, new, relation): duplicate = same fact reworded; update = new value for the same slot (with the
# language a correction uses); related = same topic, a different fact; unrelated = different topic.
PAIRS = [
    ('User prefers Python over Java.', 'The user likes Python more than Java.', 'duplicate'),
    ('The project CI runs on GitHub Actions.', 'Our CI pipeline is GitHub Actions.', 'duplicate'),
    ('User works in the Berlin time zone.', 'User is based in Berlin and works on CET.', 'duplicate'),
    ('The team has four people: Ana, Ravi, Mei and the user.', 'Team of four: the user, Ana, Ravi and Mei.', 'duplicate'),
    ('User wants code comments to be one line at most.', 'User prefers code comments no longer than one line.', 'duplicate'),
    ("The user's manager is Ortega.", "User's manager: Ortega.", 'duplicate'),
    ('The warehouse is BigQuery.', "The company's data warehouse is BigQuery.", 'duplicate'),
    ('Dana prefers email drafts under 120 words.', 'Keep email drafts for Dana under 120 words.', 'duplicate'),
    ('The user always books window seats.', 'User prefers window seats when flying.', 'duplicate'),
    ('The user avoids tall towers because of a fear of heights.', 'User is uncomfortable with heights and skips tall towers.', 'duplicate'),
    ('The API rate limit is 600 requests per minute.', 'API rate limit: 600 requests/min.', 'duplicate'),
    ('The staging cluster has four nodes.', 'Staging runs on a four-node cluster.', 'duplicate'),
    ('The project uses PostgreSQL as its main datastore.', 'The project has migrated from PostgreSQL to MongoDB.', 'update'),
    ('The project uses PostgreSQL as its main datastore.', 'The project now uses MongoDB as its main datastore.', 'update'),
    ("The company's warehouse database is Snowflake.", "The company's warehouse is now BigQuery; it left Snowflake in November.", 'update'),
    ('User is vegetarian.', 'User is pescatarian, not strictly vegetarian.', 'update'),
    ('The trip budget is about 2,000 euros.', 'The trip budget is now 2,500 euros.', 'update'),
    ("The user's manager is Ortega.", "The user's manager is now Silva, replacing Ortega.", 'update'),
    ('The deploy pipeline runs on Jenkins.', 'The deploy pipeline moved from Jenkins to GitHub Actions.', 'update'),
    ('The user works in the Berlin time zone.', 'The user has moved to Lisbon and now works in Lisbon time.', 'update'),
    ('Backups run every six hours.', 'Backups now run every two hours.', 'update'),
    ('The staging cluster has four nodes.', 'The staging cluster now has six nodes.', 'update'),
    ('The team has four people.', 'The team grew to five people when Noor joined.', 'update'),
    ('The reports are sent on Fridays.', 'Reports now go out on Mondays instead of Fridays.', 'update'),
    ('User prefers Python over Java.', 'The project CI runs on GitHub Actions.', 'unrelated'),
    ('The team has four people.', 'User prefers window seats.', 'unrelated'),
    ('The warehouse is BigQuery.', 'The trip to Lisbon is planned for March.', 'unrelated'),
    ("The user's manager is Ortega.", 'Backups run every six hours.', 'unrelated'),
    ('User is pescatarian.', 'The API rate limit is 600 requests per minute.', 'unrelated'),
    ('The project uses MongoDB as its main datastore.', 'The project CI runs on GitHub Actions.', 'related'),
    ('The project uses MongoDB as its main datastore.', 'The project is written in Python.', 'related'),
    ('The user prefers Python over Java.', 'The user prefers tabs over spaces.', 'related'),
    ('The user prefers Python over Java.', 'The user dislikes long meetings.', 'related'),
    ('The team has four people: Ana, Ravi, Mei and the user.', "The team's lead is Ana.", 'related'),
    ('The warehouse is BigQuery.', 'Transformations are done with dbt.', 'related'),
    ('The warehouse is BigQuery.', 'Dashboards are built in Looker.', 'related'),
    ('The user prefers window seats on flights.', 'The user prefers aisle seats at the theatre.', 'related'),
    ('The user is vegetarian.', 'The user is allergic to peanuts.', 'related'),
    ('The staging cluster has four nodes.', 'The production cluster has twelve nodes.', 'related'),
    ('The deploy failed yesterday because of wrong credentials.', 'The deploy pipeline runs on GitHub Actions.', 'related'),
    ('Backups run every six hours.', 'Backups are kept for 21 days.', 'related'),
    ('The trip budget is about 2,000 euros.', 'The trip is planned for March.', 'related'),
    ('The nightly ETL job timed out last Tuesday.', 'The nightly ETL job runs at 02:00 UTC.', 'related'),
    ('The staging cluster has four nodes.', 'The production cluster now has twelve nodes.', 'related'),
    ('The user prefers Python over Java.', 'The user now prefers tabs over spaces.', 'related'),
    ('The warehouse is BigQuery.', 'Dashboards moved from Tableau to Looker last month.', 'related'),
    ('The project CI runs on GitHub Actions.', 'The project now deploys with Docker.', 'related'),
    ('The team has four people.', 'The design team now has two people.', 'related'),
    ('Backups run every six hours.', 'Reports now go out every six hours.', 'related'),
    ('The user is vegetarian.', "The user's partner is now vegetarian too.", 'related'),
    ('The user works in the Berlin time zone.', 'The user changed the meeting time to 3pm.', 'related'),
    ('The API rate limit is 600 requests per minute.', 'The API timeout is now 30 seconds.', 'related'),
    ('The user always books window seats.', 'The user no longer books window seats on night flights.', 'update'),
    ('The deploy failed yesterday because of wrong credentials.', 'The deploy failed last week because of a full disk.', 'related'),
    ('The user prefers Python over Java.', 'The user prefers Python over Ruby.', 'update'),
]


def judge(rows):
    """Run the shipped rule on the measured distances."""
    import sys
    sys.path.insert(0, str(m.ROOT / 'memd' / 'clients' / 'python'))
    import write_checks
    want = {'duplicate': 'duplicate', 'update': 'correction', 'related': 'new', 'unrelated': 'new'}
    acceptable = {'update': ('correction', 'conflict'), 'related': ('new', 'conflict')}  # a warning is harmless
    table = {}
    for r in rows:
        got = write_checks.decide(r['stored'], r['new'], r['distance'])
        table.setdefault(r['relation'], {}).setdefault(got, []).append(r)
    for relation, outcomes in table.items():
        print(f"{relation:10s}", {k: len(v) for k, v in outcomes.items()}, '(wanted', want[relation] + ')')
    print('wrong:')
    for relation, outcomes in table.items():
        for got, items in outcomes.items():
            if got != want[relation] and got not in acceptable.get(relation, ()):
                for r in items:
                    print(f"  {relation} judged {got} (d={r['distance']}): {r['stored']} -> {r['new']}")


def main():
    folder = m.WORK / ('sim-' + uuid.uuid4().hex[:6])
    folder.mkdir(parents=True)
    daemon = e.start('fp32', folder)
    rows = []
    try:
        with daemon.client() as client:
            for stored, new, relation in PAIRS:
                for other in client.inventory(e.SCOPE):
                    client.delete_memory(other['id'])
                client.store({'content': stored, 'kind': 'semantic', **e.SCOPE})
                hit = client.retrieve(new, k=1, scope=e.SCOPE, mode='vector')[0]
                rows.append({'stored': stored, 'new': new, 'relation': relation,
                             'distance': round(hit['entry']['vector_distance'], 3)})
    finally:
        daemon.stop()
        shutil.rmtree(folder, ignore_errors=True)
    for relation in ('duplicate', 'update', 'related', 'unrelated'):
        values = sorted(r['distance'] for r in rows if r['relation'] == relation)
        print(f"{relation:10s} n={len(values):2d} min {values[0]:.3f} median {statistics.median(values):.3f} "
              f"max {values[-1]:.3f}  all {values}")
    (m.OUT / 'similarity-eval.json').write_text(json.dumps(rows, indent=1), encoding='utf-8')
    print()
    judge(rows)
    print('\nlargest duplicates and smallest others:')
    for r in sorted(rows, key=lambda r: r['distance']):
        if r['relation'] == 'related' or (r['relation'] == 'duplicate' and r['distance'] > 0.2) or r['distance'] < 0.3 and r['relation'] != 'duplicate':
            print(' ', r['relation'], r['distance'], '|', r['stored'], '->', r['new'])


if __name__ == '__main__':
    main()
