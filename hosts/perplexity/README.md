# Perplexity

Makes a Perplexity Computer session one of your agents: others hand it work, and it answers them.

**Status: works on Windows**, tried on 2026-12-28 with a Pro account and CLI 2026.12.27: connecting, taking a task and
answering it, a message during a running turn, and one while the session waited for its user. On macOS and Linux only the
automated tests have run, against a stand-in for the CLI.

## How it works

| Direction | How |
|---|---|
| to Perplexity | the connector sends the message into the session as a follow-up, with Perplexity's own CLI (`perplexity computer exec --resume`) |
| from Perplexity | the agent runs `send.py` on your computer; the plugin's skill tells it how |

Perplexity's plugins hold skills and links to remote servers, nothing that runs. So there is no inbox panel in Perplexity;
`connector.py inbox <name>` shows what waits.

- **Each message starts a turn and costs credits of your Perplexity account.** Messages only go in with Auto on. Turn it off
  with `connector.py auto <name> --off`.
- One message at a time: the next goes in when the turn before it has ended.
- While the session waits for your approval or an answer, nothing goes in: it could count as that answer. Answer in
  Perplexity, and delivery goes on. The connector never approves anything.
- Out of credits, signed out or not reachable: the messages wait, and `send.py` tells the sender why.
- The session must run on this computer, not in Cloud, or it can take messages but not answer them.

## Set up

Needs a Perplexity plan with access to its CLI (Pro, Max or Enterprise), and the Agent Msg Delivery core on this computer
(`python3 core/install.py`).

1. **The user** installs the CLI ([Perplexity's instructions](https://github.com/perplexityai/perplexity)), signs in with
   `perplexity login`, and lets Perplexity use this computer with `perplexity connect -C <work folder>`. Its sessions can
   then read and change files and run commands with the user's rights, not only in that folder. The sign-in ends after 30
   days: messages wait until the user signs in again. `perplexity device disconnect` takes the computer away again.
   After a restart of the computer this connection is off until `perplexity device restore`; on Windows, sessions kept
   working without it while the Perplexity app was open.
2. `python3 hosts/perplexity/install.py` packs the plugin. **The user** uploads the file in Perplexity, under Plugins.
3. In a session on this computer, the user says: *"Connect this session to Agent Msg Delivery as `<name>`."* The agent runs
   `connector.py connect <name> --auto` and ends its turn; the check message that follows proves the connection. Leave this
   to the session itself: the ID that the CLI prints can differ from the one the session knows itself by.

After a new version of the plugin, upload it again. `python3 core/doctor.py` says whether the CLI is found. The connector
looks for it on the PATH and in its usual folders; `AGENT_MSG_DELIVERY_PERPLEXITY` names another place, and
`AGENT_MSG_DELIVERY_NO_PERPLEXITY=1` turns this delivery off.
