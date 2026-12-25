# Delivery when a session is not running

Auto delivers a message into a session without a click. That needs something that runs for the session: a plugin, a
sidecar or a hook. Host apps stop those. This page says when that happens, and what the connector does about it.

## When a session goes quiet

| Host | What was measured (Windows 11, December 2026) |
|---|---|
| Claude desktop, normal Code session | the app stops the session's process after about 60 minutes idle |
| Claude desktop, scheduled-task session | after about 15 minutes idle |
| Claude desktop, any session | the app keeps about five processes, and fewer when memory is short; it stops the one idle longest |
| Codex desktop | nothing runs for a conversation while no Inbox panel is open in it |
| Cursor | delivery needs `/inbox` once per Cursor start; otherwise a message goes in when a reply ends |

These are the apps' own rules and can change with any version. `connector.py health` shows for each session with
Auto on whether something polls it (`consumer=`).

## What the connector does

The connector checks every 5 seconds for sessions with Auto on that have a message waiting and nothing polling them.

- **Claude desktop.** It asks the other Claude sessions that run in the app to start the stopped one. One of them takes
  it up: its Agent Msg Inbox plugin (0.9.9 or later) sends the session a short wake-up message through the app's own session
  tools, and the plugin there delivers what waits. This costs the stopped session one short turn, and nothing in the one
  that sent it. When no session takes it up within 15 seconds, the front desk session gets a message asking it to do
  that. A session that still does not start is asked for again after 2 minutes, 15 minutes and then every hour. The
  app's log (`main.log`) tells the connector at once when a session was stopped; without it, the session counts as
  stopped after 3 minutes without a heartbeat.
- **Codex.** It puts the message in the conversation's own queue and opens `codex://threads/wake/<thread>`, which runs
  the queue without switching the window. It never takes over a conversation that another Codex process has open.
- **Permission prompts.** A session that waits for a person to answer a prompt takes no messages. The connector does
  not answer it; it tells the front desk session once.
- **Another kind of session, still stuck after 3 minutes.** The front desk session gets one message about it.

Nothing is ever redirected to another session, and waking never sends a message twice: it only lets the session's own
plugin deliver its own queue.

## It does not change the page you are on

A stopped session is started from inside the Claude app, by a short message from another session. That changes nothing on
screen, and works with the screen off.

Opening a session's link also starts it, but brings the Claude app to the front, on that session's page. The connector
does that only when all of this holds:

- the session has been stuck for 3 minutes, so nothing else could start it;
- nobody has touched the keyboard or mouse for 10 minutes (where that cannot be read, no link is opened), no full-screen
  app runs, and the screen is on: with the screen off the app starts nothing from a link;
- the app shows a session on this computer, so that page can be put back. It is, as soon as the session runs or you
  return, unless you have moved to another page.

The app is never left on its "new session" page. When nothing can start the session, its messages wait until you open it.

To turn waking off, set `AGENT_MSG_DELIVERY_NO_WAKE=1` for the connector.

## By hand

```sh
python3 ~/.agent-msg-delivery/core/connector.py health        # what waits, and which sessions nothing polls
python3 ~/.agent-msg-delivery/core/watchdog.py                # one check, changes nothing
python3 ~/.agent-msg-delivery/core/watchdog.py --wake         # and wake what is stuck
python3 ~/.agent-msg-delivery/core/observe.py report          # how long messages waited, from the connector's half-hourly notes
```

## "Result unknown"

A message is marked as handed over before it goes in, so a crash can never send it twice. If nothing confirms the
delivery, it becomes "Result unknown" and is not sent again. One case is certain: the app stopped the session right
after the hand-over, and the conversation's own record does not contain the message. Then the connector queues it
again, up to two times.
