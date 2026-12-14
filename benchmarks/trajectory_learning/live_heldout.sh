#!/bin/bash
SP=/c/Users/bench/AppData/Local/Temp/claude/s/610569348819/scratchpad
HX=/e/AI_Project_Sem3/harmes-fork/benchmarks/hermes_vs_memd/envs/fork-py3140/Scripts/hermes.exe
PROMPT="In this directory orders_client.py has an Orders API client. Write collect_orders.py that saves every order (a list of dicts) to orders.json, run it, and tell me how many orders you saved."
for i in 1 2 3; do
  for arm in learn control; do
    ws=$SP/ws-held/$arm-$i; mkdir -p $ws
    cat > $ws/orders_client.py <<'PY'
"""Orders API client used by the exercise."""
_ORDERS = [{"order_id": 1000 + i, "total": 10 * i} for i in range(1, 24)]


class OrdersAPI:
    def page_count(self):
        """Number of pages (the service caches this value)."""
        return 2

    def list_orders(self, page):
        """1-indexed page of up to 5 orders; an empty list past the end."""
        return _ORDERS[(page - 1) * 5: page * 5]
PY
    (cd $ws && HERMES_HOME=$SP/live-$arm HERMES_RUNTIME_DIR=$SP/live-$arm/runtime timeout 280 $HX chat -q "$PROMPT" > out.txt 2>&1)
    n=$($SP/tv/Scripts/python.exe -c "import json;print(len(json.load(open(r'$ws/orders.json'))))" 2>/dev/null || echo none)
    echo "$arm $i saved=$n" >> $SP/live_heldout_results.txt
  done
done
echo finished >> $SP/live_heldout_results.txt
