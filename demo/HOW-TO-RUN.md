# Running the demo agent

`demo_agent.py` plays the AI agent. It sends the proposal's demo payments to your
guardrails API one by one and prints what happened to each. It uses only
Python's standard library, so there's nothing to install.

Tested on 1 Jan 2027 against `pre-production` at c144a5c, with a fresh database.
`sample-output.txt` shows the full output.

## Where to put it

Copy `demo_agent.py` into a new `demo/` folder at the root of `ledger-service`,
then commit it yourself.

## Run it

1. Start the stack: `docker compose up -d`
2. Set up the database (first time only):
   `docker compose exec web python manage.py migrate`
   `docker compose exec web python manage.py seed`
3. Check that your own `.env` has `THROTTLE_RATE_ANON=100/minute` and
   `THROTTLE_RATE_USER=100/minute`. One run sends about 20 requests.
4. On your laptop (not inside Docker), from the repo folder:
   `python demo/demo_agent.py`
   Press Enter to move to each step. Use `--no-pause` for a rehearsal run.

Each run registers a new agent with a fresh budget, so you can do as many takes
as you like. To use an agent you already have, set `AGENT_API_KEY` and `AGENT_ID`.
If your API isn't on localhost:8000, set `LEDGER_BASE_URL`.

## Before recording

- Make the terminal font large and clear the screen (`clear`) before you start.
- Freezing an agent doesn't write an audit event yet, so the log in step 8
  doesn't show the freeze. The narration doesn't claim that it does.
