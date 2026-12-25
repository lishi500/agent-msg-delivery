"""macOS notification for a newly arrived inbox message. Clicking it opens the addressed session in its own app
(Codex: codex://threads/<id>; Claude desktop: claude://code/continue?session=local_...)."""
import os
import shutil
import sys
import subprocess
from inbox_store import Store, display_sender

NOTIFIER = shutil.which('terminal-notifier') or '/opt/homebrew/bin/terminal-notifier'


def announce(msg, auto_on=False):
    """Best effort: returns False (and never raises) if the notifier is missing or fails."""
    if sys.platform == 'win32' or os.environ.get('AGENT_MSG_DELIVERY_NO_NOTIFY'):
        return False
    if not shutil.which(NOTIFIER) and not NOTIFIER.startswith('/'):
        return False
    if msg.get('to'):
        title = 'Agent Msg Inbox · %s' % (msg.get('toName') or 'session')
        url = msg.get('toLink') or ('codex://threads/%s' % msg['to'] if (msg.get('toHost') or 'codex') == 'codex' else None)
        if auto_on and str(msg['to']).startswith('pull-'):
            auto_on = Store.pull_auto_eligible(msg)
        tail = 'Auto is active.' if auto_on else ('Click to open the session.' if url else 'Open the session’s inbox to deliver it.')
    else:
        title = 'Agent Msg Inbox · not addressed'
        url = 'codex://'
        tail = 'Open any session’s inbox to deliver it.'
    files = msg.get('attachments') or []
    if files:
        tail = '%d file%s attached. %s' % (len(files), '' if len(files) == 1 else 's', tail)
    try:
        subprocess.run([NOTIFIER, '-title', title, '-subtitle', 'From %s' % display_sender(msg),
                        '-message', '%s\n%s' % (msg['preview'][:120], tail),
                        *(['-open', url] if url else []), '-group', 'agent-inbox-%s' % msg['id']],
                       check=True, timeout=10, capture_output=True)
        return True
    except Exception:
        return False
