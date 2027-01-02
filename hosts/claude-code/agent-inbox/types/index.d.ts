export type InboxMessage = {
  id: string
  seq: number
  sender: string
  /** Optional UI label from the shared store; sender remains the delivery address. */
  displaySender?: string
  to: string | null
  toName: string | null
  preview: string
  body: string
  receivedAt: number
  status: 'pending' | 'submitting' | 'submitted' | 'unknown' | 'dismissed'
  /** Set when an ignored message was restored: only a click may deliver it, never Auto. */
  noAuto?: boolean
  attempt?: { mode: string; threadId: string; epoch: number | null; at: number }
  attachments?: Attachment[]
  /** Only on the copy returned by reserve: the exact text to enter into the conversation. */
  deliveryText?: string
  /** Set on messages that came through the relay: the machine they came from ('relay' for its notices). */
  origin?: { device: string; sender: string; to: string; displayName?: string; space?: string }
}

/** Who other machines can reach: the front desk, a listed session, one that can only be answered, or none. */
export type Visibility = 'front' | 'shared' | 'reply' | 'local'

export type Profile = {
  summary: string
  /** In the first space (or the only one). */
  visibility: Visibility
  sharedSet: boolean
  sharedBy?: By | null
  repliesUntil?: number | null
  /** Who can reach it in each space this machine joined (only when it joined at least one). */
  reach?: Record<string, Visibility>
}

/** Who changed something: a person in a panel, the session's agent, a connector.py command, or Agent Msg Inbox itself. */
export type By = 'person' | 'agent' | 'cli' | 'auto'

/** The front desk: who holds it, since when, set by whom, and the last changes (newest last). */
export type DeskView = {
  name: string | null
  threadId: string | null
  since: number | null
  by: By | null
  seen: number | null
  log: { at: number; by: By; fromName: string | null; toName: string | null }[]
  /** For a space: its own front desk, none there, or the machine's default. */
  source?: 'space' | 'none' | 'default'
}

/** What the pane shows for one opened attachment: its text, or why it could not be shown. */
export type FilePreview = { key: string; name: string; path?: string; text?: string; truncated?: boolean; error?: string }

/** A read-only copy of a text file, made when the message was sent. */
export type Attachment = { name: string; size: number; sha256: string; path: string }

export type OtherSession = {
  threadId: string
  name: string
  pending: number
  host: string
  link: string | null
}

export type AutoView = {
  state: 'off' | 'active' | 'paused'
  epoch: number
  enabledAt?: number
  cutoff?: number
  only?: string[] // names of the sessions it is limited to; absent: everyone
  pausedReason?: string | null
}

export type Snapshot = {
  session: { threadId: string; name: string; host: string } & Partial<Profile>
  /** This machine's front desk, by name (null: none, messages for the machine show in every session). */
  frontDesk?: string | null
  desk?: DeskView
  /** The spaces (relays) this machine joined, first one first, and the front desk of each. */
  spaces?: string[]
  desks?: Record<string, DeskView>
  messages: InboxMessage[]
  unaddressed: InboxMessage[]
  otherSessions: OtherSession[]
  auto: AutoView
}

export type Role = 'master' | 'admin' | 'member'

/** A session on this machine, from the shared store. */
export type LocalSession = {
  threadId: string
  name: string
  host: string
  link: string | null
  pending: number
  lastSeen: number | null
  auto: string
  current: boolean
} & Partial<Profile>

/** A machine on the relay, with the sessions it publishes. */
export type Machine = {
  name: string
  displayName: string
  lastSeen: number | null
  role: Role
  frontDesk?: string | null
  sessions: RemoteSession[]
  me: boolean
}

export type RemoteSession = { name: string; host: string; summary?: string; state?: string; front?: boolean; seen?: number | null }

export type Invite = { id: string; role: string; createdBy: string; expires: number; note: string; usesLeft?: number }

/** One space (relay) this machine joined, as the Team tab shows it. */
export type SpaceView = {
  space: string
  relay: string
  device: string
  me?: { device: string; displayName: string; role: Role; handover: { from: string; to: string } | null }
  machines?: Machine[]
  invites?: Invite[]
  relayError?: string
}

/** What the Team and Settings tabs show; read on demand, not every poll. Times are the bridge's, in seconds.
 * The one-space fields (relay, device, me, machines, invites, relayError) are those of the first space. */
export type TeamView = {
  local: LocalSession[]
  frontDesk?: string | null
  desk?: DeskView
  desks?: Record<string, DeskView>
  spaces?: SpaceView[]
  joined: boolean
  now: number
  relay?: string
  device?: string
  me?: { device: string; displayName: string; role: Role; handover: { from: string; to: string } | null }
  machines?: Machine[]
  invites?: Invite[]
  relayError?: string
  /** When the pane got it, in ms of the session clock. */
  fetchedAt: number
}

export type Tab = 'inbox' | 'team' | 'settings'

/** The result of the last action: a success fades by itself, a failure stays until dismissed. */
export type Notice = { text: string; tone: 'ok' | 'bad'; at: number }

/** One entry of the problems log in Settings. The same problem again bumps its count instead of adding a line. */
export type Problem = {
  id: string
  at: number
  kind: 'inbox' | 'delivery' | 'relay' | 'session'
  title: string
  detail: string
  count: number
}

/** The inbox could not be read (the poll failed): since when, how many polls in a row, and the last reason. */
export type ConnState = { since: number; fails: number; detail: string }

/** What the Invite button is doing. The message itself is never kept here: it holds a code. */
export type InviteState = { space: string; role: 'member' | 'admin'; phase: 'making' | 'copied' | 'shown' | 'failed'; detail?: string }

declare module 'claude-code' {
  interface PluginState {
    'agent-inbox': {
      snap: Snapshot | null
      expanded: string[]
      confirmAuto: boolean
      /** Recent shows the 3 newest finished messages; true also shows the older ones. */
      showOlder: boolean
      notice: Notice | null
      preview: FilePreview | null
      tab: Tab
      team: TeamView | null
      problems: Problem[]
      /** Problems newer than this (ms) mark the Settings tab. */
      problemsSeenAt: number
      conn: ConnState | null
      /** The machine whose removal waits for a second click. */
      confirmKick: string | null
      /** The Delivery row's details, opened with its ? button. */
      modeHelp: boolean
      /** A front desk pick that would replace the current holder, waiting for Replace or Cancel ('' = none). */
      confirmDesk: { threadId: string; label: string; space?: string; previous: string } | null
      /** Team: the last press of Invite and what came of it, shown until Done; null = none. */
      invite: InviteState | null
      /** Team: the space shown (several spaces); null = this session's space. */
      space: string | null
    }
  }
}
