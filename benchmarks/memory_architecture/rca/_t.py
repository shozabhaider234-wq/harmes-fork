from benchmarks.memory_architecture.rca.memd_probe import *
from memd.clients.python.context_builder import ContextBuilder
NS="hermes:77f5fc49738c8475d915ce67f75c35f360bdcb7e9f8ff7b88399ffaac0669971"
q="user preference maximum number of bullet points in things written for them"
with daemon() as mk:
    with mk() as c:
        hits=c.retrieve(q,k=10,scope={"namespace":NS,"access_scope":"private","agent_id":None},mode="hybrid")
        hits+=c.retrieve(q,k=10,scope={"namespace":NS+":user","access_scope":"private","agent_id":None},mode="hybrid")
b=ContextBuilder(minimum_utility_per_token=0.0)
for det,bud in (("normal",1000),("brief",300),("deep",2000),("exhaustive",4000)):
    p=b.build(hits,token_budget=bud,detail=det,budget_reason="x")
    print(det, len(hits), repr(p.text[:700]))
