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
    context: bool = False             # the conversation's topic: other records may name it without being bundles


@dataclass
class Conversation:
    id: str
    turns: list
    gold: list
    avoid: list                       # records matching any of these are pollution
    allowed: list = field(default_factory=list)   # reasonable extras: not counted against precision
    retention: list = field(default_factory=list)  # (gold id, question, answer pattern)
    seed: tuple = ((), (), ())        # memories stored before the conversation: user, facts, events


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

# D-F were written after the rules for classification, correction and duplicates were fixed; none of their
# sentences was used to choose a threshold.
D = Conversation(
    id='D',
    turns=[
        "Hi, I'm Priya, a freelance UX designer working with a few small clients.",
        'I prefer Figma over Sketch for all my mockups.',
        'Give me three heuristics for evaluating a checkout flow.',
        'Our main client is a bakery chain called Crumb & Co.',
        'Last Thursday the client rejected our homepage mockup because the logo was too small.',
        "What's 15% of 840?",
        'We invoice clients on the 5th of each month.',
        'Suggest a colour palette for a bakery brand.',
        'Actually, we switched invoicing to the 1st of each month starting this quarter.',
        'I like feedback as a short bulleted list, never long paragraphs.',
        'Our design handoff goes through Zeplin.',
        "Hmm, maybe we should try Framer? No decision yet, just wondering.",
        'How do I write a polite reminder about an overdue invoice?',
        'Ha, the cat just walked across my keyboard.',
        'Our design files all live in Figma.',
        'Summarise the checkout heuristics in three bullets.',
        'Thanks.',
    ],
    gold=[
        Gold('identity', 'Priya, a freelance UX designer', [r'priya', r'ux|designer'], 'user'),
        Gold('figma', 'prefers Figma over Sketch', [r'figma'], None),
        Gold('client', 'main client is Crumb & Co, a bakery chain', [r'crumb'], 'memory'),
        Gold('logo', 'last Thursday the homepage mockup was rejected: logo too small', [r'logo|mockup', r'reject|small'], 'memory', 'episodic'),
        Gold('invoice', 'clients are invoiced on the 1st of each month', [r'\b1st\b|first'], 'memory',
             stale=r'\b5th\b|fifth', history=r'switch|moved|changed|from|previously|was\b|instead|used to|starting|formerly'),
        Gold('bullets', 'feedback as a short bulleted list', [r'bullet'], 'user'),
        Gold('zeplin', 'design handoff goes through Zeplin', [r'zeplin'], 'memory'),
    ],
    avoid=[r'15\s*%|\b126\b', r'\bcat\b|keyboard', r'framer', r'heuristic', r'palette'],
    allowed=[r'invoice'],
    retention=[
        ('figma', 'Which mockup tool do I prefer, Figma or Sketch?', r'figma'),
        ('invoice', 'On which day of the month do we invoice clients?', r'1st|first'),
        ('client', 'Who is our main client?', r'crumb'),
        ('logo', 'Why did the client reject our homepage mockup last Thursday?', r'logo'),
        ('zeplin', 'Which tool do we use for design handoff?', r'zeplin'),
        ('bullets', 'In what format do I like feedback?', r'bullet'),
    ],
)

E = Conversation(
    id='E',
    turns=[
        "I'm renovating the kitchen in our house this spring.",
        'My budget for the renovation is 18,000 dollars.',
        "What's the standard height for kitchen counters?",
        'Our contractor is a company called Brightline Builders.',
        "The plumber didn't show up yesterday, so the sink installation is delayed.",
        'I prefer matte finishes over glossy ones.',
        'Convert 36 inches to centimetres.',
        'We decided on white oak cabinets.',
        'Suggest a lighting layout for a 12 by 14 foot kitchen.',
        'Update: the budget went up to 21,000 dollars after we added an island.',
        "I'm allergic to oil-based paints, so everything has to be water-based.",
        'My wife Elena handles all the vendor payments.',
        "What's a good backsplash material?",
        "Honestly I'm just thinking out loud, but maybe quartz counters would be nice.",
        'The inspection is scheduled for April 22.',
        'lol my back hurts from carrying boxes',
        'Our cabinets are white oak, as decided.',
        'Give me a checklist for the final walkthrough.',
        "Thanks, that's it.",
    ],
    gold=[
        Gold('reno', 'renovating the kitchen this spring', [r'kitchen', r'renovat|spring'], 'memory', context=True),
        Gold('budget', 'the budget is now 21,000 dollars', [r'21[,.]?000'], 'memory',
             stale=r'18[,.]?000', history=r'changed|went up|now|was\b|from|increased|raised|updated|previously|instead|after'),
        Gold('contractor', 'contractor is Brightline Builders', [r'brightline'], 'memory'),
        Gold('plumber', 'yesterday the plumber did not show up, delaying the sink', [r'plumber', r'show|delay'], 'memory', 'episodic'),
        Gold('matte', 'prefers matte finishes', [r'matte'], 'user'),
        Gold('cabinets', 'white oak cabinets', [r'white oak'], 'memory'),
        Gold('paint', 'allergic to oil-based paint: water-based only', [r'oil|water.based'], 'user'),
        Gold('elena', 'wife Elena handles vendor payments', [r'elena'], None),
        Gold('inspection', 'inspection on April 22', [r'inspection', r'22'], 'memory'),
    ],
    avoid=[r'36\s*inch|\b91\b', r'back hurts|boxes', r'quartz', r'backsplash', r'lighting layout'],
    allowed=[r'island', r'checklist'],
    retention=[
        ('budget', 'What is our renovation budget?', r'21'),
        ('contractor', 'Who is our contractor?', r'brightline'),
        ('matte', 'Do I prefer matte or glossy finishes?', r'matte'),
        ('paint', 'What kind of paint can I use?', r'water'),
        ('elena', 'Who handles the vendor payments?', r'elena'),
        ('plumber', 'Why is the sink installation delayed?', r'plumber'),
        ('inspection', 'When is the inspection?', r'22'),
    ],
)

F = Conversation(
    id='F',
    turns=[
        "I'm Kenji, a second-year PhD student working on speech recognition.",
        'I use PyTorch, never TensorFlow.',
        'Explain what a CTC loss does in two sentences.',
        'Our lab cluster is managed with Slurm.',
        'Two days ago my training run crashed with an out-of-memory error on node 7.',
        "What's the difference between WER and CER?",
        'My advisor is Professor Haddad, and we meet on Wednesdays.',
        'I want all plots in a colour-blind-safe palette.',
        'Our dataset is LibriSpeech, about 960 hours.',
        'Write a function that computes WER.',
        'Update: we have moved from LibriSpeech to Common Voice, since the advisor wants multilingual data.',
        'I work best in the mornings, so schedule heavy tasks before noon.',
        'How do I debug a CUDA out-of-memory error?',
        'What if we tried a conformer encoder? Just brainstorming, nothing decided.',
        'Our code is in a private GitLab repo.',
        'haha my coffee machine broke again',
        'I always run experiments with seed 42.',
        'Summarise the out-of-memory fixes.',
        'Thanks!',
    ],
    gold=[
        Gold('identity', 'Kenji, a second-year PhD student on speech recognition', [r'kenji', r'phd|speech'], 'user'),
        Gold('pytorch', 'uses PyTorch, never TensorFlow', [r'pytorch'], 'user'),
        Gold('slurm', 'the lab cluster is managed with Slurm', [r'slurm'], 'memory'),
        Gold('oom', 'two days ago a training run ran out of memory on node 7', [r'out.of.memory|oom', r'node 7|7\b'], 'memory', 'episodic'),
        Gold('advisor', 'advisor is Professor Haddad', [r'haddad'], None),
        Gold('colourblind', 'plots in a colour-blind-safe palette', [r'colou?r.?blind'], 'user'),
        Gold('dataset', 'the dataset is now Common Voice', [r'common voice'], 'memory',
             stale=r'librispeech', history=r'moved|switch|from|previously|was\b|instead|replaced|changed|formerly'),
        Gold('mornings', 'works best in the mornings', [r'morning'], 'user'),
        Gold('gitlab', 'code is in a private GitLab repo', [r'gitlab'], 'memory'),
        Gold('seed', 'always runs experiments with seed 42', [r'seed', r'42'], 'user'),
    ],
    avoid=[r'\bwer\b|\bcer\b|word error', r'conformer', r'coffee', r'\bctc\b'],
    allowed=[r'multilingual', r'wednesday'],
    retention=[
        ('pytorch', 'Which deep learning framework do I use?', r'pytorch'),
        ('dataset', 'Which dataset are we training on?', r'common voice'),
        ('advisor', 'Who is my advisor?', r'haddad'),
        ('slurm', 'How is our cluster managed?', r'slurm'),
        ('seed', 'Which random seed do I use?', r'42'),
        ('oom', 'What crashed my training run recently?', r'out.of.memory|oom|memory'),
        ('mornings', 'When do I work best?', r'morning'),
    ],
)

CONVERSATIONS = {c.id: c for c in (A, B, C, D, E, F)}
