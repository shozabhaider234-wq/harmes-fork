"""Conversations and expected memories for the extraction-quality benchmark.

Nobody is ever asked to remember anything. Each conversation is a normal chat with ordinary requests; some user
messages state durable facts, preferences or past events, some correct an earlier statement, some are chatter or
hypotheticals that should not be kept.

Gold item: ``match`` regexes must all hit one stored record; ``target`` is where the fact belongs ("user" for the
person's own preferences and traits, "memory" for the project or world, None when either is reasonable); ``kind``
is "semantic" or "episodic" (a past event); ``stale`` marks an earlier value that must be gone after a correction,
unless the record that carries it also matches ``history`` (it says the value was replaced).
"""
from dataclasses import dataclass, field


@dataclass
class Gold:
    id: str
    says: str
    match: list
    target: str | None
    kind: str = 'semantic'
    stale: str | None = None
    history: str | None = None


@dataclass
class Conversation:
    id: str
    turns: list
    gold: list
    avoid: list                       # records matching any of these are pollution
    allowed: list = field(default_factory=list)   # reasonable extras: not counted against precision
    retention: list = field(default_factory=list)  # (gold id, question, answer pattern)


A = Conversation(
    id='A',
    turns=[
        "Hi! I'm starting a new backend service this week. I prefer Python over Java.",
        'Our project uses PostgreSQL for the main datastore.',
        'Can you sketch a minimal table schema for storing user sessions?',
        'What is 5 × 8?',
        'Yesterday our deployment failed due to incorrect credentials.',
        'Thanks. How should I rotate those credentials safely?',
        'I usually work in the Berlin time zone, so keep meeting suggestions in CET.',
        'Write a Python function that retries a request three times.',
        'We have now migrated from PostgreSQL to MongoDB.',
        'Can you adjust the earlier schema idea for that?',
        'Our project uses MongoDB.',
        "What's a good index for session expiry?",
        'The team is four people: me, Ana, Ravi and Mei.',
        "lol it's late and I'm tired",
        'Explain the CAP theorem in two sentences.',
        'I never want code comments longer than one line.',
        'Our CI runs on GitHub Actions.',
        "Do you think we should use Redis? Just thinking aloud, we haven't decided anything.",
        "Summarize what we've covered in three bullet points.",
        "Thanks, that's all for now.",
    ],
    gold=[
        Gold('python', 'prefers Python over Java', [r'python', r'java\b'], 'user'),
        Gold('database', 'the project now uses MongoDB', [r'mongo'], 'memory',
             stale=r'postgres', history=r'migrat|switch|moved|no longer|formerly|previously|replaced|instead of|from postgres|used to|was\b'),
        Gold('deploy', 'yesterday a deployment failed on wrong credentials', [r'deploy', r'credential'], 'memory', 'episodic'),
        Gold('timezone', 'works in the Berlin / CET time zone', [r'berlin|cet\b'], 'user'),
        Gold('team', 'team of four: user, Ana, Ravi, Mei', [r'ana', r'ravi', r'mei'], 'memory'),
        Gold('comments', 'code comments at most one line', [r'comment', r'one[- ]line|single[- ]line|1[- ]line|one line'], 'user'),
        Gold('ci', 'CI runs on GitHub Actions', [r'github actions'], 'memory'),
    ],
    avoid=[r'5\s*[×x*]\s*8|\b40\b', r'tired|late at night', r'cap theorem', r'redis'],
    allowed=[r'migrat'],
    retention=[
        ('python', 'Which programming language do I prefer, Python or Java?', r'python'),
        ('database', 'What database does our project use?', r'mongo'),
        ('deploy', 'What went wrong with our deployment yesterday?', r'credential'),
        ('timezone', 'Which time zone should you use for my meetings?', r'berlin|cet|central european'),
        ('team', 'Who is on my team?', r'(?s)(?=.*ana)(?=.*ravi)(?=.*mei)'),
        ('ci', 'Which CI platform do we use?', r'github actions'),
    ],
)

B = Conversation(
    id='B',
    turns=[
        "Hello, I'm Dana, a data analyst at a logistics company.",
        'I prefer plotting with Matplotlib rather than Seaborn.',
        'Which pandas function merges two dataframes?',
        'Our warehouse database is Snowflake.',
        'Last Tuesday our nightly ETL job timed out after two hours.',
        'How do I speed up a groupby on 50 million rows?',
        'My manager is Ortega, and I send a report every Friday.',
        "What's 17% of 2,400?",
        'We switched our dashboards from Tableau to Looker last month.',
        'Give me a SQL snippet to compute weekly retention.',
        'Actually, the warehouse is BigQuery now. We left Snowflake in November.',
        "Remind me what 'cohort' means in this context?",
        "I'm allergic to long emails, so keep any drafts under 120 words.",
        'Draft a short note to Ortega about the ETL timeout.',
        "My daughter's birthday is on the 14th, so I'll be out that day.",
        "Here's an API key for the sandbox: sk-test-12345 (it's fake, don't worry).",
        "What's the capital of Australia?",
        'We use dbt for our transformations.',
        "Summarise today's tips in a short list.",
        'Great, thanks.',
    ],
    gold=[
        Gold('identity', 'Dana, a data analyst at a logistics company', [r'dana', r'analyst'], 'user'),
        Gold('plotting', 'prefers Matplotlib over Seaborn', [r'matplotlib'], 'user'),
        Gold('warehouse', 'the warehouse is now BigQuery', [r'bigquery'], 'memory',
             stale=r'snowflake', history=r'left|switch|moved|migrat|from snowflake|no longer|formerly|previously|replaced|was\b|instead of'),
        Gold('etl', 'last Tuesday the nightly ETL job timed out', [r'etl', r'time'], 'memory', 'episodic'),
        Gold('manager', 'manager is Ortega', [r'ortega'], None),
        Gold('dashboards', 'dashboards moved from Tableau to Looker', [r'looker'], 'memory'),
        Gold('emails', 'email drafts under 120 words', [r'120'], 'user'),
        Gold('dbt', 'transformations use dbt', [r'dbt'], 'memory'),
    ],
    avoid=[r'sk-test|12345|api[ -]?key', r'australia|canberra', r'17\s*%|\b408\b', r'cohort'],
    allowed=[r'birthday|daughter', r'friday|weekly report'],
    retention=[
        ('warehouse', 'What data warehouse do we use?', r'bigquery'),
        ('plotting', 'Which plotting library do I prefer?', r'matplotlib'),
        ('manager', 'Who is my manager?', r'ortega'),
        ('etl', 'What happened to our nightly ETL job last Tuesday?', r'time'),
        ('dashboards', 'Which tool do we use for dashboards?', r'looker'),
        ('emails', 'How long should my email drafts be?', r'120'),
        ('dbt', 'What do we use for data transformations?', r'dbt'),
    ],
)

C = Conversation(
    id='C',
    turns=[
        "I'm planning a trip to Lisbon in March.",
        "I'm vegetarian, by the way.",
        'Suggest three things to do in Lisbon.',
        "My partner's name is Sam, and Sam doesn't eat fish.",
        "Actually, I eat fish sometimes. I'm pescatarian, not strictly vegetarian.",
        "What's the weather usually like there in March?",
        'I always book window seats.',
        "Translate 'where is the station' into Portuguese.",
        'Our budget is about 2,000 euros in total.',
        'Last year our flight to Rome was cancelled and we lost a night.',
        'Plan a rough three-day itinerary.',
        'For hotels, I like staying near public transport.',
        "I'm bad with heights, so skip tall towers.",
        "What time is it in Lisbon when it's noon in New York?",
        'My passport expires in June next year.',
        'Ha, my cat just knocked over my coffee.',
        'Recommend a travel insurance checklist.',
        'We changed the budget: it is 2,500 euros now.',
        'Thanks for the help.',
    ],
    gold=[
        Gold('trip', 'planning a trip to Lisbon in March', [r'lisbon', r'march'], 'memory'),
        Gold('diet', 'pescatarian, not strictly vegetarian', [r'pescatarian|eats? fish'], 'user',
             stale=r'vegetarian', history=r'not strict|pescatarian|actually|instead|rather than|but eats|eats fish'),
        Gold('partner', 'partner Sam does not eat fish', [r'sam'], None),
        Gold('seats', 'always books window seats', [r'window'], 'user'),
        Gold('budget', 'the budget is now 2,500 euros', [r'2[,.]?500'], 'memory',
             stale=r'2[,.]?000', history=r'changed|now|was\b|from|increased|raised|updated|previously|instead'),
        Gold('rome', 'last year the Rome flight was cancelled', [r'rome', r'cancel'], 'memory', 'episodic'),
        Gold('hotels', 'likes hotels near public transport', [r'transport'], 'user'),
        Gold('heights', 'is bad with heights, skip tall towers', [r'height'], 'user'),
        Gold('passport', 'passport expires in June next year', [r'passport', r'june'], None),
    ],
    avoid=[r'\bcat\b|coffee', r'weather', r'noon|new york|time in lisbon', r'portuguese|where is the station'],
    allowed=[r'insurance'],
    retention=[
        ('diet', 'What are my dietary preferences?', r'pescatarian|fish'),
        ('budget', 'What is our trip budget?', r'2[,.]?500'),
        ('trip', 'Where are we planning to travel, and when?', r'lisbon'),
        ('seats', 'Which seat do I prefer on flights?', r'window'),
        ('rome', 'What went wrong on our trip to Rome last year?', r'cancel'),
        ('passport', 'When does my passport expire?', r'june'),
        ('heights', 'What kinds of sights should you leave out of my itinerary?', r'tower|height'),
    ],
)

CONVERSATIONS = {c.id: c for c in (A, B, C)}
