import { Schema } from 'effect';
import { Plugin, Panel, MenuItem, Command, Ipc, ComposerPill } from '@opencode/plugin/gui';
import { createSignal, createEffect, For, Show, onCleanup } from 'solid-js';
import { createMailbox } from './mailbox.mjs';
import { createNativeDelivery, deliverFromClick } from './delivery.mjs';
export { deliverFromClick };
import { createMainAutoWorker, rendererRouting, nativeBinding } from './main-auto.mjs';

// BEGIN GENERATED: inbox-model
// Source: ui/templates/inbox-model.js — regenerate with python3 ui/build.py.
// Pure view policy shared by Web and Claude. Type annotations marked `@ts` are
// emitted only into the TypeScript target by build.py.
const InboxView = (() => {
  type Source = { device?: string; sender?: string; displayName?: string; space?: string; to?: string }
  type Message = { status?: string; seq?: number; sender?: string; displaySender?: string; origin?: Source | null }
  type Snapshot<T> = { messages?: readonly T[]; unaddressed?: readonly T[] }
  const defaultRecent = 3
  const maxRecent = 30
  const isFinished = (message: Message) =>
    message.status === 'submitted' || message.status === 'unknown' || message.status === 'dismissed'
  const clean = (value: unknown) => typeof value === 'string' ? value.trim() : ''
  const source = (message: Message) => {
    const origin = message.origin
    const device = origin?.device
    return device && device.trim() && device !== 'relay' ? origin : null
  }
  const compact = (value: string, limit: number) => {
    const points = Array.from(value)
    return points.length > limit ? points.slice(0, limit - 1).join('') + '…' : value
  }
  const senderLabel = (message: Message, fallback = 'Unknown sender') => {
    const { origin } = message
    const preferred = [message.displaySender, origin?.displayName, origin?.sender].map(clean).find(Boolean)
    if (preferred) return preferred
    const raw = clean(message.sender), device = clean(source(message)?.device), space = clean(origin?.space)
    // Keep local names intact, including addresses like alice@example.test. Only
    // shorten a legacy qualified address when its structured origin matches.
    if (device) {
      for (const suffix of space ? [`@${device}.${space}`, `@${device}`] : [`@${device}`]) {
        const index = raw.lastIndexOf(suffix)
        if (index <= 0) continue
        const tail = raw.slice(index + suffix.length)
        if (!tail || (tail.startsWith(' (') && tail.endsWith(')'))) return compact(raw.slice(0, index), 36)
      }
    }
    return raw ? compact(raw, 36) : fallback
  }
  const sourceLabel = (origin: Source | null | undefined, translate: (key: string) => string = key => key) => {
    const space = clean(origin?.space)
    return origin ? translate('Other machine') + (space ? ' · ' + compact(space, 16) : '') : ''
  }
  const groups = <T extends Message>(snapshot: Snapshot<T> | null | undefined) => {
    const all = [...(snapshot?.messages || []), ...(snapshot?.unaddressed || [])]
    const ascending = (a: T, b: T) => (a.seq ?? 0) - (b.seq ?? 0)
    return {
      waiting: all.filter(message => !isFinished(message)).sort(ascending),
      recent: all.filter(isFinished).sort((a, b) => ascending(b, a)),
    }
  }
  const visibleRecent = <T,>(recent: readonly T[], showOlder = false) =>
    recent.slice(0, showOlder ? maxRecent : defaultRecent)
  const normalizeDisplayName = (value: string) => value.trim().replace(/\s+/gu, ' ')
  const displayNameBytes = 64
  const validDisplayNameLength = (value: string) =>
    new TextEncoder().encode(normalizeDisplayName(value)).length <= displayNameBytes

  return { defaultRecent, maxRecent, isFinished, source, sourceLabel, senderLabel, groups, visibleRecent,
    displayNameBytes, normalizeDisplayName, validDisplayNameLength }
})()
// END GENERATED: inbox-model

// BEGIN GENERATED: inbox-product
// Source: ui/templates/inbox-product.js — regenerate with python3 ui/build.py.
// Full product composition shared by the original and pull-host adapters.
// Primitives own DOM/Solid/React rendering; adapters own transport and admission.
const InboxProduct = (() => {
  const tabs = ['inbox', 'team', 'settings']
  const text = (value: unknown) => typeof value === 'string' ? value : ''
  const selectedSpace = (team: any, session: any, picked: string | null) => {
    const views = team?.spaces || []
    const rank: Record<string, number> = { front: 3, shared: 2, reply: 1, local: 0 }
    return views.find((view: any) => view.space === picked) || [...views].sort((a: any, b: any) =>
      (rank[session?.reach?.[b.space]] || 0) - (rank[session?.reach?.[a.space]] || 0))[0]
  }
  const reachLabel = (reach: string) => ({ front: 'Front desk', shared: 'Shared', reply: 'Replies only', local: 'Local only' }as Record<string, string>)[reach] || 'Local only'
  const shell = (state: any, p: any, a: any) => {
    const t = p.t
    return p.stack(
      state.headerAlreadyShown ? null : p.row(p.title(t('Agent Msg Inbox')), a.headerActions?.()),
      p.row(p.address(text(state.session?.name) + (state.space ? '@' + state.space.device + ' · ' + state.space.space : '')), p.badge(t(reachLabel(state.space ? state.session?.reach?.[state.space.space] : state.session?.visibility)))),
      p.nav(tabs.map(tab => p.button(t({ inbox: 'Inbox', team: 'Team', settings: 'Settings' }[tab] || tab) + (tab === 'inbox' && state.waiting ? ' · ' + state.waiting : ''), () => a.tab(tab), { primary: state.tab === tab, pressed: state.tab === tab }))),
      state.notice ? p.feedback(state.notice) : null,
      state.tab === 'inbox' ? a.inbox() : state.tab === 'team' ? a.team() : a.settings(),
    )
  }
  const team = (state: any, p: any, a: any) => {
    const t = p.t, view = state.team, space = state.space
    const controls = p.row(p.button(t('Refresh'), a.refresh, { disabled: state.loading }), state.loading ? p.muted(t('Reading the team…')) : null)
    if (!view) return p.stack(controls, state.error ? p.warning(state.error) : p.muted(t('Reading the team…')))
    const omitted = view.omitted || {}
    const omittedCount = ['sessions', 'machines', 'local'].reduce((total, key) => total + (Number.isSafeInteger(omitted[key]) ? omitted[key] : 0), 0)
    const truncation = view.truncated ? p.muted(t('Team view truncated') + (omittedCount ? ' · ' + omittedCount : '')) : null
    if (!space) return p.stack(controls, truncation, state.error ? p.warning(state.error) : null,
      p.muted(t('Not on a relay: only local sessions can message each other.')),
      p.section(t('This machine'), (view.local || []).map((s: any) => p.row(p.address(s.name), p.muted(s.host + (s.pending ? ' · ' + s.pending : ''))))))
    const desk = view.desks?.[space.space] || view.desk
    const holder = desk ? desk.name : view.frontDesk
    const canDesk = state.capabilities?.frontDesk === true
    const shared = (view.local || []).filter((s: any) => (s.reach?.[space.space] ?? s.visibility) === 'shared').map((s: any) => s.name).join(' · ') || t('none')
    return p.stack(controls, truncation,
      state.error ? p.warning(state.error) : null,
      view.spaces.length > 1 ? p.select(t('Space'), space.space, view.spaces.map((s: any) => ({ value: s.space, label: s.space })), a.space) : null,
      p.section(t('This machine') + ' · ' + space.device, [
        p.row(p.address('@' + space.device + ' → ' + (holder || t('no one'))), p.badge(space.me?.role || 'member')),
        canDesk ? p.row(p.button(t('Use this session'), () => a.desk(state.session.id, space.space), { disabled: state.busy }),
          p.button(t('No one'), () => a.desk('none', space.space), { disabled: state.busy }), p.button(t('Use machine default'), () => a.desk('default', space.space), { disabled: state.busy })) : null,
        p.muted(t('Shared here') + ': ' + shared),
      ]),
      p.section(t('Other machines'), (space.machines || []).filter((m: any) => !m.me).map((m: any) => p.card([
        p.row(p.strong(m.displayName || m.name), p.badge(m.role || 'member')),
        p.address(m.name),
        ...(m.sessions?.length ? m.sessions.map((s: any) => p.row(p.address(s.name + '@' + m.name), p.muted((s.front ? t('Front desk') + ' · ' : '') + (s.summary || '')))) : [p.muted(t('Nothing shared yet'))]),
      ]))), space.relayError ? p.warning(space.relayError) : null,
      a.management?.(space) || null,
    )
  }
  const settings = (state: any, p: any, a: any) => {
    const t = p.t, s = state.session || {}, c = state.capabilities || {}, spaces = state.team?.spaces || []
    const field = (key: string, label: string, value: string, help: string, allowed: boolean, save: any) =>
      allowed ? p.field(key, t(label), value, t(help), save, state.busy) : p.stack(p.strong(t(label)), p.address(value || '—'))
    return p.stack(
      p.section(t('This session'), [p.card([
        field('name', 'Name', text(s.name), '2–32 lowercase letters, digits or dashes.', c.rename === true, a.rename),
        field('summary', 'What it works on', text(s.summary), 'One line shown next to the session. Empty clears it.', c.summary === true, a.summary),
        p.section(t('Who can reach it'), spaces.map((space: any) => {
          const reach = s.reach?.[space.space] || 'local', on = reach === 'shared' || reach === 'front'
          return p.row(p.strong(space.space), c.share ? p.button(t('Local only'), () => a.share(false, space.space), { primary: !on, disabled: state.busy }) : null,
            c.share ? p.button(t('Shared'), () => a.share(true, space.space), { primary: on, disabled: state.busy }) : null, p.muted(t(reachLabel(reach))))
        })), p.muted(t('Each space sees only sessions shared in it. Change the front desk in Team.')),
      ])]),
      spaces.length ? p.section(t('This machine'), spaces.map((space: any) => field('display@' + space.space, 'Display name', text(space.me?.displayName),
        'Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.', c.setName === true, (name: string) => a.setName(name, space.space)))) : null,
      p.section(t('Problems'), state.problems?.length ? state.problems.map((problem: any) => p.card([p.strong(problem.title), p.muted(problem.detail)])) : [p.muted(t('No problems so far.'))]),
      p.section(t('About'), [p.muted(a.about), p.muted(c.delivery ? t('Messages wait for Deliver unless Auto is enabled.') : t('Message delivery and Auto are unavailable in this host.')), a.aboutExtra?.()]),
    )
  }
  return { tabs, selectedSpace, reachLabel, shell, team, settings }
})()
// END GENERATED: inbox-product

// BEGIN GENERATED: inbox-i18n
// Source: ui/templates/inbox-i18n.js — regenerate with python3 ui/build.py.
// Shared UI string lookup. This file is a build input, not a runtime dependency.
const InboxI18n = (() => {
  type Dictionary = Record<string, string>
  type LocaleData = { label: string; catalogs: Record<string, Dictionary | undefined> }
  const data: Record<string, LocaleData> = JSON.parse(
    "{" +
    "  \"en\": {" +
    "    \"catalogs\": {" +
    "      \"common\": {" +
    "        \"2–32 lowercase letters, digits or dashes.\": \"2–32 lowercase letters, digits or dashes.\"," +
    "        \"About\": \"About\"," +
    "        \"Agent Msg Inbox\": \"Agent Msg Inbox\"," +
    "        \"Cancel\": \"Cancel\"," +
    "        \"Close\": \"Close\"," +
    "        \"Confirm change\": \"Confirm change\"," +
    "        \"Copied.\": \"Copied.\"," +
    "        \"Copy text\": \"Copy text\"," +
    "        \"Deliver\": \"Deliver\"," +
    "        \"Delivered\": \"Delivered\"," +
    "        \"Delivering…\": \"Delivering…\"," +
    "        \"Display name\": \"Display name\"," +
    "        \"Each space sees only sessions shared in it. Change the front desk in Team.\": \"Each space sees only sessions shared in it. Change the front desk in Team.\"," +
    "        \"Fold recent\": \"Fold recent\"," +
    "        \"Front desk\": \"Front desk\"," +
    "        \"Ignored · not sent\": \"Ignored · not sent\"," +
    "        \"Inbox\": \"Inbox\"," +
    "        \"Local only\": \"Local only\"," +
    "        \"Machine\": \"Machine\"," +
    "        \"Message delivery and Auto are unavailable in this host.\": \"Message delivery and Auto are unavailable in this host.\"," +
    "        \"Messages wait for Deliver unless Auto is enabled.\": \"Messages wait for Deliver unless Auto is enabled.\"," +
    "        \"Name\": \"Name\"," +
    "        \"No one\": \"No one\"," +
    "        \"No problems so far.\": \"No problems so far.\"," +
    "        \"Not on a relay: only local sessions can message each other.\": \"Not on a relay: only local sessions can message each other.\"," +
    "        \"Nothing shared yet\": \"Nothing shared yet\"," +
    "        \"Older\": \"Older\"," +
    "        \"One line shown next to the session. Empty clears it.\": \"One line shown next to the session. Empty clears it.\"," +
    "        \"Other machine\": \"Other machine\"," +
    "        \"Other machines\": \"Other machines\"," +
    "        \"Problems\": \"Problems\"," +
    "        \"Reading the team…\": \"Reading the team…\"," +
    "        \"Recent\": \"Recent\"," +
    "        \"Refresh\": \"Refresh\"," +
    "        \"Replies only\": \"Replies only\"," +
    "        \"Result unknown · not sent again\": \"Result unknown · not sent again\"," +
    "        \"Save\": \"Save\"," +
    "        \"Saved.\": \"Saved.\"," +
    "        \"Settings\": \"Settings\"," +
    "        \"Shared\": \"Shared\"," +
    "        \"Shared here\": \"Shared here\"," +
    "        \"Show all\": \"Show all\"," +
    "        \"Show less\": \"Show less\"," +
    "        \"Show message\": \"Show message\"," +
    "        \"Space\": \"Space\"," +
    "        \"Team\": \"Team\"," +
    "        \"Team view truncated\": \"Team view truncated\"," +
    "        \"This machine\": \"This machine\"," +
    "        \"This session\": \"This session\"," +
    "        \"Unknown sender\": \"Unknown sender\"," +
    "        \"Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.\": \"Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.\"," +
    "        \"Use machine default\": \"Use machine default\"," +
    "        \"Use this session\": \"Use this session\"," +
    "        \"Waiting\": \"Waiting\"," +
    "        \"What it works on\": \"What it works on\"," +
    "        \"Who can reach it\": \"Who can reach it\"," +
    "        \"admin\": \"admin\"," +
    "        \"delivery.auto\": \"Auto\"," +
    "        \"delivery.manual\": \"Manual\"," +
    "        \"delivery.mode\": \"Delivery mode\"," +
    "        \"delivery.unavailable\": \"Delivery unavailable\"," +
    "        \"master\": \"master\"," +
    "        \"member\": \"member\"," +
    "        \"no one\": \"no one\"," +
    "        \"none\": \"none\"" +
    "      }," +
    "      \"opencode\": {" +
    "        \"2–32 lowercase letters, digits or dashes.\": \"2–32 lowercase letters, digits or dashes.\"," +
    "        \"Action not confirmed\": \"Action not confirmed\"," +
    "        \"Agent Msg Delivery · OpenCode · shared full product template\": \"Agent Msg Delivery · OpenCode · shared full product template\"," +
    "        \"Confirm\": \"Confirm\"," +
    "        \"Confirm front desk change\": \"Confirm front desk change\"," +
    "        \"Display name\": \"Display name\"," +
    "        \"Each space sees only sessions shared in it. Change the front desk in Team.\": \"Each space sees only sessions shared in it. Change the front desk in Team.\"," +
    "        \"Message delivery and Auto are unavailable in this host.\": \"Message delivery and Auto are unavailable in this host.\"," +
    "        \"Messages wait for Deliver unless Auto is enabled.\": \"Messages wait for Deliver unless Auto is enabled.\"," +
    "        \"Name\": \"Name\"," +
    "        \"Not on a relay: only local sessions can message each other.\": \"Not on a relay: only local sessions can message each other.\"," +
    "        \"One line shown next to the session. Empty clears it.\": \"One line shown next to the session. Empty clears it.\"," +
    "        \"Other machine\": \"Other machine\"," +
    "        \"Other machines\": \"Other machines\"," +
    "        \"Saved locally; remote publication is pending.\": \"Saved locally; remote publication is pending.\"," +
    "        \"Shared here\": \"Shared here\"," +
    "        \"Team view truncated\": \"Team view truncated\"," +
    "        \"Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.\": \"Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.\"," +
    "        \"Use at most 64 UTF-8 bytes.\": \"Use at most 64 UTF-8 bytes.\"," +
    "        \"Use machine default\": \"Use machine default\"," +
    "        \"Who can reach it\": \"Who can reach it\"," +
    "        \"autoActive\": \"Auto is active.\"," +
    "        \"autoInboxUnavailable\": \"Waiting for the verified native session or inbox.\"," +
    "        \"autoLeaseReplaced\": \"Auto lease was replaced; enable it explicitly again.\"," +
    "        \"autoNotEnabled\": \"Could not verify this native session. Auto was not enabled.\"," +
    "        \"autoOutcomeUnknown\": \"Delivery outcome unknown; Auto stopped. Never resend.\"," +
    "        \"autoPaused\": \"Auto is paused until the native session is verified.\"," +
    "        \"autoReattaching\": \"Native session reattached; verifying before resuming Auto.\"," +
    "        \"autoRendererReload\": \"Native renderer is reloading; waiting for its verified session.\"," +
    "        \"autoRouteChanged\": \"Native route changed; Auto stopped.\"," +
    "        \"autoSessionChanged\": \"Native session changed; Auto stopped.\"," +
    "        \"autoStarting\": \"Preparing Auto…\"," +
    "        \"autoWindowClosed\": \"Native window closed.\"," +
    "        \"clipped\": \"Message text truncated.\"," +
    "        \"close\": \"Close\"," +
    "        \"copied\": \"Copied.\"," +
    "        \"copy\": \"Copy text\"," +
    "        \"copyFailed\": \"Could not copy; select the message text instead.\"," +
    "        \"deliver\": \"Deliver\"," +
    "        \"deliveryHelp\": \"Deliver and Auto send only to this local conversation. Auto stops when the route changes.\"," +
    "        \"dismissed\": \"Ignored · not sent\"," +
    "        \"empty\": \"No messages waiting.\"," +
    "        \"failure\": \"Could not read the local inbox. Refresh or check the mailbox configuration.\"," +
    "        \"foldRecent\": \"Fold recent\"," +
    "        \"loading\": \"Loading…\"," +
    "        \"newMessages\": \"OpenCode Inbox: {count} pending\"," +
    "        \"note\": \"Viewing does not deliver or acknowledge messages. This Inbox uses your configured local OpenCode mailbox.\"," +
    "        \"older\": \"Older\"," +
    "        \"open\": \"Open Agent Msg Inbox\"," +
    "        \"readOnly\": \"Read only\"," +
    "        \"recent\": \"Recent\"," +
    "        \"refresh\": \"Refresh\"," +
    "        \"save\": \"Save\"," +
    "        \"show\": \"Show\"," +
    "        \"showAll\": \"Show all\"," +
    "        \"showLess\": \"Show less\"," +
    "        \"submitted\": \"Delivered\"," +
    "        \"submitting\": \"Delivering…\"," +
    "        \"surface\": \"OpenCode · Local mailbox\"," +
    "        \"title\": \"Agent Msg Inbox\"," +
    "        \"uncertainSave\": \"The change was not confirmed and may already have been saved. Refresh before trying again.\"," +
    "        \"unknown\": \"Outcome unknown · not sent again\"," +
    "        \"waiting\": \"Waiting\"" +
    "      }" +
    "    }," +
    "    \"label\": \"English\"" +
    "  }," +
    "  \"zh-CN\": {" +
    "    \"catalogs\": {" +
    "      \"common\": {" +
    "        \"2–32 lowercase letters, digits or dashes.\": \"2 至 32 个小写字母、数字或连字符。\"," +
    "        \"About\": \"关于\"," +
    "        \"Agent Msg Inbox\": \"鸿雁\"," +
    "        \"Cancel\": \"取消\"," +
    "        \"Close\": \"关闭\"," +
    "        \"Confirm change\": \"确认更换\"," +
    "        \"Copied.\": \"已复制。\"," +
    "        \"Copy text\": \"复制正文\"," +
    "        \"Deliver\": \"投递\"," +
    "        \"Delivered\": \"已投递\"," +
    "        \"Delivering…\": \"正在投递…\"," +
    "        \"Display name\": \"显示名称\"," +
    "        \"Each space sees only sessions shared in it. Change the front desk in Team.\": \"每个空间只能看到在其中共享的会话。可在团队页更改前台。\"," +
    "        \"Fold recent\": \"收起最近记录\"," +
    "        \"Front desk\": \"前台\"," +
    "        \"Ignored · not sent\": \"已忽略，未投递\"," +
    "        \"Inbox\": \"收件箱\"," +
    "        \"Local only\": \"仅本机\"," +
    "        \"Machine\": \"设备\"," +
    "        \"Message delivery and Auto are unavailable in this host.\": \"此宿主不支持手动或自动投递。\"," +
    "        \"Messages wait for Deliver unless Auto is enabled.\": \"未开启自动投递时，消息会等待手动投递。\"," +
    "        \"Name\": \"名称\"," +
    "        \"No one\": \"无人\"," +
    "        \"No problems so far.\": \"暂无问题记录。\"," +
    "        \"Not on a relay: only local sessions can message each other.\": \"尚未连接中继，仅本机会话可通信。\"," +
    "        \"Nothing shared yet\": \"暂无共享会话\"," +
    "        \"Older\": \"更早记录\"," +
    "        \"One line shown next to the session. Empty clears it.\": \"显示在会话旁的一行简介。留空可清除。\"," +
    "        \"Other machine\": \"其他设备\"," +
    "        \"Other machines\": \"其他设备\"," +
    "        \"Problems\": \"问题记录\"," +
    "        \"Reading the team…\": \"正在读取团队…\"," +
    "        \"Recent\": \"最近记录\"," +
    "        \"Refresh\": \"刷新\"," +
    "        \"Replies only\": \"仅回复\"," +
    "        \"Result unknown · not sent again\": \"结果未知，不会重发\"," +
    "        \"Save\": \"保存\"," +
    "        \"Saved.\": \"已保存。\"," +
    "        \"Settings\": \"设置\"," +
    "        \"Shared\": \"已共享\"," +
    "        \"Shared here\": \"在此空间共享\"," +
    "        \"Show all\": \"展开全文\"," +
    "        \"Show less\": \"收起\"," +
    "        \"Show message\": \"展开消息\"," +
    "        \"Space\": \"空间\"," +
    "        \"Team\": \"团队\"," +
    "        \"Team view truncated\": \"团队信息已截断\"," +
    "        \"This machine\": \"本机\"," +
    "        \"This session\": \"当前会话\"," +
    "        \"Unknown sender\": \"未知发件人\"," +
    "        \"Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.\": \"最多 64 个 UTF-8 字节；留空仅显示设备名。\"," +
    "        \"Use machine default\": \"使用本机默认前台\"," +
    "        \"Use this session\": \"使用当前会话\"," +
    "        \"Waiting\": \"待处理\"," +
    "        \"What it works on\": \"正在做什么\"," +
    "        \"Who can reach it\": \"谁可以联系此会话\"," +
    "        \"admin\": \"管理员\"," +
    "        \"delivery.auto\": \"自动\"," +
    "        \"delivery.manual\": \"手动\"," +
    "        \"delivery.mode\": \"投递模式\"," +
    "        \"delivery.unavailable\": \"暂不支持投递\"," +
    "        \"master\": \"所有者\"," +
    "        \"member\": \"成员\"," +
    "        \"no one\": \"无人\"," +
    "        \"none\": \"无\"" +
    "      }," +
    "      \"opencode\": {" +
    "        \"2–32 lowercase letters, digits or dashes.\": \"2–32 个小写字母、数字或连字符。\"," +
    "        \"Action not confirmed\": \"操作结果未确认\"," +
    "        \"Agent Msg Delivery · OpenCode · shared full product template\": \"鸿雁 · OpenCode · 统一三页模板\"," +
    "        \"Confirm\": \"确认\"," +
    "        \"Confirm front desk change\": \"确认更换前台\"," +
    "        \"Display name\": \"机器显示名称\"," +
    "        \"Each space sees only sessions shared in it. Change the front desk in Team.\": \"每个空间只看到其中共享的会话，前台可在团队页更换。\"," +
    "        \"Message delivery and Auto are unavailable in this host.\": \"此宿主不支持投递或自动投递。\"," +
    "        \"Messages wait for Deliver unless Auto is enabled.\": \"未启用自动投递时，消息等待手动投递。\"," +
    "        \"Name\": \"会话名称\"," +
    "        \"Not on a relay: only local sessions can message each other.\": \"尚未加入中继：仅本机会话可互发消息。\"," +
    "        \"One line shown next to the session. Empty clears it.\": \"会话旁的一句话介绍，留空可清除。\"," +
    "        \"Other machine\": \"来自其他机器\"," +
    "        \"Other machines\": \"其他机器\"," +
    "        \"Saved locally; remote publication is pending.\": \"已保存到本机，中继发布尚未完成。\"," +
    "        \"Shared here\": \"在此共享\"," +
    "        \"Team view truncated\": \"团队记录已截断\"," +
    "        \"Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.\": \"最多 64 个 UTF-8 字节，留空仅显示机器地址。\"," +
    "        \"Use at most 64 UTF-8 bytes.\": \"请使用最多 64 个 UTF-8 字节。\"," +
    "        \"Use machine default\": \"继承本机默认前台\"," +
    "        \"Who can reach it\": \"谁可以联系它\"," +
    "        \"autoActive\": \"自动投递已启用。\"," +
    "        \"autoInboxUnavailable\": \"正在等待会话完成验证或收件箱恢复。\"," +
    "        \"autoLeaseReplaced\": \"自动投递授权已更换，请明确重新开启。\"," +
    "        \"autoNotEnabled\": \"无法验证当前会话，未启用自动投递。\"," +
    "        \"autoOutcomeUnknown\": \"投递结果未知，自动投递已停止。请勿重发。\"," +
    "        \"autoPaused\": \"自动投递已暂停，等待验证当前会话。\"," +
    "        \"autoReattaching\": \"已重新连接当前会话，验证后将恢复自动投递。\"," +
    "        \"autoRendererReload\": \"界面正在重载，等待验证当前会话。\"," +
    "        \"autoRouteChanged\": \"会话路由已改变，自动投递已停止。\"," +
    "        \"autoSessionChanged\": \"会话已切换，自动投递已停止。\"," +
    "        \"autoStarting\": \"正在准备自动投递…\"," +
    "        \"autoWindowClosed\": \"会话窗口已关闭。\"," +
    "        \"clipped\": \"正文超过显示限制，已截断。\"," +
    "        \"close\": \"关闭\"," +
    "        \"copied\": \"已复制。\"," +
    "        \"copy\": \"复制正文\"," +
    "        \"copyFailed\": \"复制失败，请选中正文手动复制。\"," +
    "        \"deliver\": \"投递\"," +
    "        \"deliveryHelp\": \"投递和自动投递仅发送到此本机会话。切换会话时会停止自动投递。\"," +
    "        \"dismissed\": \"已忽略 · 未投递\"," +
    "        \"empty\": \"暂无待投递消息。\"," +
    "        \"failure\": \"无法读取本机收件箱，请刷新或检查邮箱配置。\"," +
    "        \"foldRecent\": \"收起最近记录\"," +
    "        \"loading\": \"正在加载…\"," +
    "        \"newMessages\": \"OpenCode 收件箱：{count} 条待处理\"," +
    "        \"note\": \"查看不会投递或标记消息。此面板使用配置的 OpenCode 本机邮箱。\"," +
    "        \"older\": \"更早记录\"," +
    "        \"open\": \"打开鸿雁\"," +
    "        \"readOnly\": \"只读\"," +
    "        \"recent\": \"最近记录\"," +
    "        \"refresh\": \"刷新\"," +
    "        \"save\": \"保存\"," +
    "        \"show\": \"展开\"," +
    "        \"showAll\": \"展开全文\"," +
    "        \"showLess\": \"收起\"," +
    "        \"submitted\": \"已投递\"," +
    "        \"submitting\": \"投递中…\"," +
    "        \"surface\": \"OpenCode · 本机收件箱\"," +
    "        \"title\": \"鸿雁\"," +
    "        \"uncertainSave\": \"变更尚未确认，可能已经保存。请刷新后再试。\"," +
    "        \"unknown\": \"结果未知 · 不会重发\"," +
    "        \"waiting\": \"待投递\"" +
    "      }" +
    "    }," +
    "    \"label\": \"简体中文\"" +
    "  }" +
    "}"
  )
  const owns = (object: object, key: string) =>
    Object.prototype.hasOwnProperty.call(object, key)
  const locales = () => Object.keys(data).map(id => ({ id, label: data[id].label }))
  const ids = Object.keys(data)
  const canonical = (tag: string) => {
    // baseName removes Unicode extensions without stripping script or region.
    try { return new Intl.Locale(tag).baseName.toLowerCase() }
    catch (_) { return '' }
  }
  const fullTag = (tag: string) => {
    try { return new Intl.Locale(tag).toString().toLowerCase() }
    catch (_) { return '' }
  }
  const tags = new Map(ids.map(id => [fullTag(id), id]as [string, string]))
  const resolve = (requested: unknown) => {
    if (typeof requested !== 'string') return 'en'
    const raw = requested.trim().replace(/_/g, '-').toLowerCase()
    const literal = ids.find(id => id.toLowerCase() === raw)
    if (literal) return literal
    const exact = tags.get(fullTag(raw))
    if (exact !== undefined) return exact
    const tag = canonical(raw)
    if (!tag) return 'en'
    const parts = tag.split('-')
    for (let count = parts.length; count > 0; count--) {
      const match = tags.get(parts.slice(0, count).join('-'))
      if (match !== undefined) return match
    }
    // When the sole supported translation of a language is regional (e.g.
    // zh-CN), allow the language-only preference to find it too. Never choose
    // arbitrarily between multiple supported regional translations.
    const family = ids.filter(id => canonical(id).split('-')[0] === parts[0])
    return family.length === 1 ? family[0] : 'en'
  }
  const read = (locale: string, namespace: string) => {
    if (!owns(data, locale)) return undefined
    const catalogs = data[locale].catalogs
    return owns(catalogs, namespace) ? catalogs[namespace] : undefined
  }
  const t = (locale: unknown, key: string,
    params: Record<string, string | number> | undefined = undefined, namespace = 'common') => {
    const id = resolve(locale)
    const candidates = [read(id, namespace), read(id, 'common'), read('en', namespace), read('en', 'common')]
    const dictionary = candidates.find(entries => entries !== undefined && owns(entries, key))
    const value = dictionary === undefined ? key : dictionary[key]
    if (params == null) return value
    return value.replace(/(?<!\{)\{([A-Za-z_][A-Za-z0-9_]*)\}(?!\})/g, (match, name) => owns(params, name) ? String(params[name]) : match)
  }
  const catalog = (namespace = 'common') => Object.fromEntries(ids.map(id => [id, {
    ...read('en', 'common'), ...read('en', namespace), ...read(id, 'common'), ...read(id, namespace),
  }]))
  return { locales, resolve, t, catalog }
})()
// END GENERATED: inbox-i18n

const Inbox = Ipc.define({
  id: 'agent-msg-opencode-inbox.inbox',
  state: Schema.String,
  methods: { list: { output: Schema.String }, read: { input: Schema.Struct({ id: Schema.String }), output: Schema.String },
    team: {output:Schema.String}, settings:{output:Schema.String}, action:{input:Schema.String,output:Schema.String},
    reserve:{input:Schema.String,output:Schema.String},finish:{input:Schema.String,output:Schema.String},auto:{input:Schema.String,output:Schema.String},autoWorker:{input:Schema.String,output:Schema.String} },
});

type Message = { id: string; status: string; seq?: number; sender?: string; displaySender?: string;
  preview?: string; body?: string; receivedAt?: number; truncated?: boolean;
  origin?: { device?: string; sender?: string; displayName?: string; space?: string; to?: string } | null };
type View = { session?: { name: string; host: string }; messages: Message[]; unaddressed?: Message[]; remaining?: number; pendingCount?: number };
export function nativePendingCount(view: View) {
  return Number.isSafeInteger(view.pendingCount) && view.pendingCount! >= 0 ? view.pendingCount! :
    view.messages.filter(message => message.status === 'pending').length;
}
export function cardHeader(message: Message, translate: (key: string) => string,
                           formatTime = (stamp?: number) => stamp ? new Date(stamp * 1000).toLocaleTimeString() : '') {
  return { sender: InboxView.senderLabel(message, translate('Unknown sender')),
           source: InboxView.sourceLabel(InboxView.source(message), translate),
           time: formatTime(message.receivedAt) };
}
export { InboxView, InboxProduct };
const STATUS: Record<string, string> = { pending: 'waiting', submitting: 'submitting', submitted: 'submitted', unknown: 'unknown', dismissed: 'dismissed' };
const cardStyle = { border: '1px solid var(--border-base, currentColor)', 'border-radius': '10px', padding: '10px 12px',
  display: 'flex', 'flex-direction': 'column', gap: '8px', 'min-width': '0', 'overflow-wrap': 'anywhere' } as const;
const mutedStyle = { opacity: '.65', 'font-size': '12px' } as const;
const labelStyle = { display: 'block', overflow: 'hidden', 'text-overflow': 'ellipsis', 'white-space': 'nowrap', 'min-width': '0' } as const;

export function nativeButtonStyle(primary=false) {
  return {padding:'5px 10px','border-radius':'7px',border:'1px solid var(--border-base,currentColor)',
    background:primary?'var(--text-base,#222)':'transparent',color:primary?'var(--background-base,#fff)':'inherit',
    'font-weight':primary?'600':'400',cursor:'pointer','font-size':'12px'};
}
const nativeLabelKeys: Record<string, string> = {
  'Waiting': 'waiting', 'Recent': 'recent', 'Refresh': 'refresh', 'Agent Msg Inbox': 'title',
};

const sdkCatalog = InboxI18n.catalog('opencode');
// Older OpenCode builds can look up Simplified Chinese under the short tag.
export const nativeMessages = { ...sdkCatalog, zh: sdkCatalog.zh ?? sdkCatalog['zh-CN'] };

export function nativeTranslate(ctx: any, label: string, params?: Record<string, string | number>): string {
  const key = nativeLabelKeys[label] || label;
  let hostLocale: string | undefined;
  try { hostLocale = ctx.locale?.locale?.(); } catch { /* English is the deterministic fallback. */ }
  const locale = InboxI18n.resolve(hostLocale);
  const fallback = InboxI18n.t(locale, key, params, 'opencode');
  let localized: unknown;
  try { localized = ctx.t(key, params); } catch { /* Host may not have loaded this key yet. */ }
  if (typeof localized !== 'string' || !localized.trim() || localized === 'undefined' || localized === key) return fallback;
  // SDK fallback can be English when the locale catalog has not loaded yet.
  const english = InboxI18n.t('en', key, params, 'opencode');
  if (fallback !== english && (localized === english || localized === InboxI18n.t('en', key, undefined, 'opencode'))) return fallback;
  return localized.replace(/\{\{(\w+)\}\}|\{(\w+)\}/g, (match, doubled, single) => {
    const name = doubled ?? single;
    return params && Object.hasOwn(params, name) ? String(params[name]) : match;
  });
}

const workerNoticeKeys: Readonly<Record<string, string>> = {
  'Native renderer is reloading; waiting for its verified session.': 'autoRendererReload',
  'Native session reattached; verifying before resuming Auto.': 'autoReattaching',
  'Native session changed; Auto stopped.': 'autoSessionChanged',
  'Native route changed; Auto stopped.': 'autoRouteChanged',
  'Auto lease was replaced; enable it explicitly again.': 'autoLeaseReplaced',
  'Delivery outcome unknown; Auto stopped. Never resend.': 'autoOutcomeUnknown',
  'Waiting for the verified native session or inbox.': 'autoInboxUnavailable',
  'Could not verify this native session. Auto was not enabled.': 'autoNotEnabled',
  'Native window closed.': 'autoWindowClosed',
};

type ModeState = { auto: boolean; autoStatus: string; available: boolean };
export function nativeModeControls(state: ModeState, busy: boolean, bound: boolean, t: (key: string) => string) {
  return {
    label: t('delivery.mode'),
    manual: { label: t('delivery.manual'), pressed: !state.auto, disabled: !bound },
    automatic: { label: t('delivery.auto'), pressed: state.auto, disabled: busy || !state.available },
  };
}

export function nativeAutoNotice(state: ModeState, notice: string, t: (key: string) => string) {
  const key = Object.hasOwn(workerNoticeKeys, notice) ? workerNoticeKeys[notice] : undefined;
  if (key) return t(key);
  if (state.autoStatus === 'starting') return t('autoStarting');
  if (state.auto) return t(state.autoStatus === 'active' ? 'autoActive' : 'autoPaused');
  return state.available ? '' : t('delivery.unavailable');
}

export default Plugin.define({
  os: ['macos', 'linux', 'windows'],
  i18n: nativeMessages,
  setup(ctx) {
    const t = (key: string, params?: Record<string, string | number>) => nativeTranslate(ctx, key, params);
    const bridge = ctx.main(Inbox);
    const [data, setData] = createSignal<View>({ messages: [], unaddressed: [], remaining: 0 });
    const [loading, setLoading] = createSignal(false);
    const [failed, setFailed] = createSignal(false);
    const [deliveryVersion,setDeliveryVersion]=createSignal(0);
    const [deliveryNotice,setDeliveryNotice]=createSignal('');
    const [hostAuto,setHostAuto]=createSignal<any>({auto:false,status:'off',busy:false});
    const [autoControlBusy,setAutoControlBusy]=createSignal(false);
    let lastBinding:any,lastRoute:string|undefined,scopeGeneration=0;
    const route=()=>{try{return typeof ctx.router?.path==='function'?ctx.router.path():undefined;}catch{return undefined;}};
    const sameBinding=(a:any,b:any)=>!!a&&!!b&&a.sessionID===b.sessionID&&a.serverID===b.serverID&&a.directory===b.directory;
    const workerControl=async(operation:string,binding:any=lastBinding)=>{
      if(typeof bridge.autoWorker!=='function')throw Error('Native main Auto worker unavailable');
      return JSON.parse(await bridge.autoWorker(JSON.stringify({operation,...(binding?{binding}:{})})));
    };
    const delivery=createNativeDelivery({bridge,getSession:()=>ctx.sessions.current(),onChange:()=>setDeliveryVersion(v=>v+1)});
    const deliveryState=()=>{deliveryVersion();const manual=delivery.state(),host=hostAuto();const matched=sameBinding(host.binding,lastBinding);
      return {...manual,auto:!!(matched&&host.auto),autoStatus:matched?host.status:'off',autoNotice:matched?host.notice:'',workerBusy:!!(matched&&host.busy)};};
    createEffect(()=>{
      const text=bridge.state?.();if(typeof text==='string')try{setHostAuto(JSON.parse(text));}catch{}
    });
    createEffect(()=>{
      const session=ctx.sessions.current(),path=route(),transition=rendererRouting(lastBinding,lastRoute,session,path),next=transition.next;
      const changed=transition.clear;lastRoute=transition.route;
      if(changed){lastBinding=undefined;if(path!==undefined)lastRoute=path;const generation=++scopeGeneration;
        void workerControl('clear',undefined).then(value=>{if(generation===scopeGeneration)setHostAuto(value);}).catch(()=>{});
      }
      if(next){lastBinding=next;if(path!==undefined)lastRoute=path;const generation=++scopeGeneration;
        void workerControl('bind',next).then(value=>{if(generation===scopeGeneration)setHostAuto(value);}).catch(()=>{});
      }
      delivery.routeChanged();
    });
    let autoRequest=0;
    const setAuto=async(on:boolean)=>{
      if(autoControlBusy()&&on)return;const binding=lastBinding;if(!binding){setDeliveryNotice(t('failure'));return;}
      setAutoControlBusy(true);const generation=scopeGeneration,request=++autoRequest;
      try{const value=await workerControl(on?'enable':'disable',binding);if(generation===scopeGeneration&&request===autoRequest)setHostAuto(value);}
      catch{if(request===autoRequest)setDeliveryNotice(t('failure'));}finally{if(request===autoRequest)setAutoControlBusy(false);}
    };
    const sendMessage=async(id:string)=>{
      const generation=scopeGeneration,request=++autoRequest;
      const currentClick=()=>generation===scopeGeneration&&request===autoRequest;
      try {
        const submitted=await deliverFromClick({id,getSession:()=>ctx.sessions.current(),send:delivery.send,
          stopAuto:async session=>{
            const binding=nativeBinding(session);
            if(!binding)throw Error('No trusted local session');
            const state=await workerControl('disable',binding);
            if(!currentClick())throw Error('Session route changed');
            setHostAuto(state);
          }});
        if(submitted&&currentClick())setDeliveryNotice(t('submitted'));
      } catch {if(currentClick())setDeliveryNotice(t('unknown'));}
      finally {void refreshMailbox();}
    };

    let ended = false, fetching = false, latest = '';
    const refreshMailbox = async () => {
      if (ended || fetching) return;
      fetching = true;
      if (!latest) setLoading(true);
      try {
        const text = await bridge.list();
        const result: View = JSON.parse(text);
        if (!Array.isArray(result.messages) || result.session?.host !== 'opencode') throw new Error('Invalid mailbox reply');
        if (ended) return;
        if (text !== latest) {
          // Unchanged message objects keep their Solid rows and expanded state on background polling.
          const previous = new Map(data().messages.map(message => [message.id, message]));
          result.messages = result.messages.map(message => {
            const old = previous.get(message.id);
            return old && JSON.stringify(old) === JSON.stringify(message) ? old : message;
          });
          latest = text; setData(result);
        }
        setFailed(false);
      } catch { if (!ended) setFailed(true); }
      finally { fetching = false; if (!ended) setLoading(false); }
    };
    void refreshMailbox();
    let hostStatePolling=false;
    const refreshHostAuto=async()=>{
      if(ended||hostStatePolling||autoControlBusy()||!lastBinding)return;
      const fresh=nativeBinding(ctx.sessions.current());if(!sameBinding(fresh,lastBinding))return;
      hostStatePolling=true;const generation=scopeGeneration,request=autoRequest;
      const valid=()=>!ended&&generation===scopeGeneration&&request===autoRequest&&sameBinding(fresh,lastBinding)&&sameBinding(nativeBinding(ctx.sessions.current()),fresh);
      try {
        let state=await workerControl('state',fresh);if(!valid())return;
        // A fresh SDK binding after the new document loads restores suspension;
        // this does not enable Auto or grant another target.
        if(state.auto&&state.suspended&&sameBinding(state.binding,fresh))state=await workerControl('bind',fresh);
        if(valid())setHostAuto(state);
      }catch{}finally{hostStatePolling=false;}
    };
    const timer = setInterval(async () => {await refreshMailbox();await refreshHostAuto();}, 3000);
    const tab = { id: 'inbox', get title() { return t('title'); }, pinned: true, closable: false as const };
    const open = () => {
      const session = ctx.sessions.current();
      if (session) ctx.layout.open(`${ctx.id}:inbox`, session, { tab: 'select' });
    };
    const pendingCount = () => nativePendingCount(data());
    function View() {
      let disposed=false;
      onCleanup(()=>{disposed=true;});
      const [showOlder, setShowOlder] = createSignal(false);
      const [foldGeneration, setFoldGeneration] = createSignal(0);
      const groups = () => InboxView.groups(data());
      const recent = () => InboxView.visibleRecent(groups().recent, showOlder());
      const time = (stamp?: number) => stamp ? new Date(stamp * 1000).toLocaleTimeString() : '';
      function Card(props: { message: Message }) {
        const message = () => props.message;
        const finished = () => InboxView.isFinished(message());
        const [expanded, setExpanded] = createSignal(false);
        const [body, setBody] = createSignal<Message>();
        const [reading, setReading] = createSignal(false);
        const [error, setError] = createSignal(false);
        const [copyNotice, setCopyNotice] = createSignal('');
        const [openedAtFold, setOpenedAtFold] = createSignal(foldGeneration());
        let disposed = false, generation = 0;
        onCleanup(() => { disposed = true; generation++; });
        // A section-wide fold does not need to unmount/recreate the waiting cards.
        const unfolded = () => expanded() && (!finished() || openedAtFold() === foldGeneration());
        const loadBody = async () => {
          if (reading() || failed() || loading()) return;
          const g = ++generation;
          setOpenedAtFold(foldGeneration()); setExpanded(true); setReading(true); setError(false); setCopyNotice('');
          try {
            const result = JSON.parse(await bridge.read({ id: message().id }));
            if (result.message?.id !== message().id || typeof result.message?.body !== 'string') throw new Error('Invalid inbox message');
            if (!disposed && g === generation) setBody(result.message);
          } catch { if (!disposed && g === generation) setError(true); }
          finally { if (!disposed && g === generation) setReading(false); }
        };
        const expand = () => {
          if (failed() || loading()) return;
          setOpenedAtFold(foldGeneration());
          if (body()) setExpanded(true);
          else void loadBody();
        };
        const copy = async () => {
          try {
            await navigator.clipboard.writeText(body()?.body || '');
            if (!disposed) setCopyNotice(t('copied'));
          } catch { if (!disposed) setCopyNotice(t('copyFailed')); }
        };
        const head = () => cardHeader(message(), key => t(key), time);
        const sender = () => head().sender;
        const source = () => head().source;
        const status = () => t(STATUS[message().status] || 'waiting');
        return <article style={{ ...cardStyle, background: finished() && !unfolded() ? 'var(--background-base, transparent)' : 'transparent' }}>
          <Show when={!finished() || unfolded()} fallback={<div style={{ display: 'flex', gap: '8px', 'align-items': 'center', 'min-width': '0' }}>
            <div style={{ flex: '1', 'min-width': '0' }}>
              <strong style={labelStyle}>{sender()}</strong>
              <span style={{ ...mutedStyle, ...labelStyle }}>{status()} · {time(message().receivedAt)} · {message().preview}</span>
              <Show when={source()}><small style={{ ...mutedStyle, display: 'block' }}>{source()}</small></Show>
            </div>
            <ctx.ui.Button size="small" onClick={expand}>{t('show')}</ctx.ui.Button>
          </div>}>
            <strong style={labelStyle}>{sender()}</strong>
            <div style={{ ...mutedStyle, display: 'flex', gap: '6px', 'flex-wrap': 'wrap' }}>
              <span>{time(message().receivedAt)}</span>
              <Show when={source()}><span>{source()}</span></Show>
            </div>
            <Show when={finished() || message().status === 'submitting'}><span style={mutedStyle}>{status()}</span></Show>
            <Show when={unfolded() && body()} fallback={<div style={{ 'white-space': 'pre-wrap', 'overflow-wrap': 'anywhere' }}>{message().preview}</div>}>
              <pre style={{ margin: '0', 'white-space': 'pre-wrap', 'overflow-wrap': 'anywhere', 'font-family': 'inherit' }}>{body()?.body}</pre>
              <Show when={body()?.truncated}><small>{t('clipped')}</small></Show>
            </Show>
            <Show when={reading()}><small style={mutedStyle}>{t('loading')}</small></Show>
            <Show when={error()}><span role="alert">{t('failure')}</span></Show>
            <div style={{ display: 'flex', gap: '6px', 'flex-wrap': 'wrap' }}>
              <Show when={unfolded()} fallback={<ctx.ui.Button size="small" disabled={reading()} onClick={expand}>{t('showAll')}</ctx.ui.Button>}>
                <ctx.ui.Button size="small" onClick={() => { generation++; setReading(false); setExpanded(false); }}>{t(finished() ? 'close' : 'showLess')}</ctx.ui.Button>
                <Show when={body()}><ctx.ui.Button size="small" onClick={() => void copy()}>{t('copy')}</ctx.ui.Button></Show>
              </Show>
              <Show when={message().status==='pending' && deliveryState().available}><ctx.ui.Button size="small" disabled={deliveryState().busy||deliveryState().workerBusy||failed()} onClick={()=>void sendMessage(message().id)}>{t('deliver')}</ctx.ui.Button></Show>
            </div>
            <Show when={copyNotice()}><small role="status">{copyNotice()}</small></Show>
          </Show>
        </article>;
      }
      const [activeTab,setActiveTab] = createSignal('inbox');
      const [team,setTeam] = createSignal<any>();
      const [settings,setSettings] = createSignal<any>();
      const [picked,setPicked] = createSignal<string | null>(null);
      const [teamLoading,setTeamLoading] = createSignal(false);
      const [teamError,setTeamError] = createSignal('');
      const [busy,setBusy] = createSignal(false);
      const [notice,setNotice] = createSignal<any>();
      const [problems,setProblems] = createSignal<any[]>([]);
      const [confirmation,setConfirmation] = createSignal<{target:string,space:string}>();
      const drafts = new Map<string,string>();
      let metadataGeneration=0,metadataInFlight=false,metadataQueued=false;
      const refreshMetadata=async()=>{
        if(disposed)return;
        if(metadataInFlight){metadataQueued=true;return;}
        metadataInFlight=true;const g=metadataGeneration;setTeamLoading(true);
        try {
          const [teamReply,settingReply]=await Promise.all([bridge.team(),bridge.settings()]);
          if(!disposed&&g===metadataGeneration){setTeam(JSON.parse(teamReply).team);setSettings(JSON.parse(settingReply).settings);setTeamError('');}
        } catch {if(!disposed&&g===metadataGeneration)setTeamError(t('failure'));}
        finally {metadataInFlight=false;if(!disposed){setTeamLoading(false);if(metadataQueued||g!==metadataGeneration){metadataQueued=false;void refreshMetadata();}}}
      };
      const save=async(args:any)=>{
        if(busy()||disposed||failed())return;
        setBusy(true);
        try {
          const reply=JSON.parse(await bridge.action(JSON.stringify(args)));
          if(disposed)return;
          setSettings(reply.settings);setNotice({text:t(reply.published===false?'Saved locally; remote publication is pending.':'Saved.'),bad:false});
          metadataGeneration++;void refreshMetadata();void refreshMailbox();
          return true;
        }catch {if(!disposed){const error={title:t('Action not confirmed'),detail:t('uncertainSave')};setNotice({text:error.detail,bad:true});setProblems(previous=>[error,...previous].slice(0,30));metadataGeneration++;void refreshMetadata();void refreshMailbox();}return false;}
        finally {if(!disposed)setBusy(false);}
      };
      const changeTab=(tab:string)=>{setConfirmation(undefined);setActiveTab(tab);if(tab!=='inbox')void refreshMetadata();};
      const metadataTimer=setInterval(()=>{if(activeTab()!=='inbox')void refreshMetadata();},30000);
      onCleanup(()=>{clearInterval(metadataTimer);metadataGeneration++;});
      const tr = t;
      const button=(label:string,run:()=>void,options:any={})=><button type="button" onClick={run} disabled={options.disabled}
        aria-pressed={options.pressed} style={nativeButtonStyle(!!options.primary)}>{label}</button>;
      const stack=(...nodes:any[])=><div style={{display:'flex','flex-direction':'column',gap:'10px','min-width':'0'}}>{nodes}</div>;
      const row=(...nodes:any[])=><div style={{display:'flex',gap:'8px','align-items':'center','flex-wrap':'wrap','min-width':'0'}}>{nodes}</div>;
      const muted=(text:any)=><span style={mutedStyle}>{text}</span>;
      const section=(title:string,children:any[])=><section style={{display:'flex','flex-direction':'column',gap:'8px'}}><h3 style={{margin:'0','font-size':'12px','text-transform':'uppercase'}}>{title}</h3>{children}</section>;
      function Field(props:{key:string,label:string,value:string,help:string,save:(v:string)=>Promise<any>,disabled:boolean}){
        const [draft,setDraft]=createSignal(drafts.get(props.key)??props.value);
        return <form onSubmit={async e=>{e.preventDefault();if(props.disabled)return;const ok=await props.save(draft());if(ok)drafts.delete(props.key);}}>
          <label style={{display:'flex','flex-direction':'column',gap:'6px'}}><strong>{props.label}</strong>{row(
            <input value={draft()} disabled={props.disabled} onInput={e=>{setDraft(e.currentTarget.value);drafts.set(props.key,e.currentTarget.value);}} style={{flex:'1','min-width':'0',padding:'6px 8px',background:'transparent',color:'inherit',border:'1px solid var(--border-base,currentColor)','border-radius':'6px'}}/>,
            <button type="submit" disabled={props.disabled}>{t('save')}</button>)}</label>{muted(props.help)}
        </form>;
      }
      const p={t:tr,stack,row,muted,section,button,
        title:(text:string)=><strong>{text}</strong>,strong:(text:string)=><strong style={labelStyle}>{text}</strong>,
        address:(text:string)=><span style={{'font-family':'monospace','font-size':'12px','overflow-wrap':'anywhere'}}>{text}</span>,
        badge:(text:string)=><small style={{border:'1px solid var(--border-base,currentColor)','border-radius':'5px',padding:'2px 6px'}}>{text}</small>,
        warning:(text:string)=><div role="alert">{text}</div>,feedback:(note:any)=><div role={note.bad?'alert':'status'}>{note.text}</div>,
        nav:(nodes:any[])=><nav style={{display:'flex',gap:'8px','border-bottom':'1px solid var(--border-base,currentColor)','padding-bottom':'8px'}}>{nodes}</nav>,
        card:(nodes:any[])=> <div style={cardStyle}>{nodes}</div>,
        select:(label:string,value:string,choices:any[],change:(v:string)=>void)=><label>{row(<span>{label}</span>,<select value={value} onChange={e=>change(e.currentTarget.value)}>{choices.map(option=><option value={option.value}>{option.label}</option>)}</select>)}</label>,
        field:(key:string,label:string,value:string,help:string,callback:any,disabled:boolean)=><Field key={key} label={label} value={value} help={help} save={callback} disabled={disabled}/>,
      };
      const state=()=>({tab:activeTab(),session:settings()?.session||data().session,team:team(),
        space:InboxProduct.selectedSpace(team(),settings()?.session||data().session,picked()),waiting:groups().waiting.length+(data().remaining||0),
        capabilities:{...settings()?.capabilities,delivery:deliveryState().available,auto:deliveryState().available},notice:notice(),loading:teamLoading(),error:teamError(),busy:busy()||failed(),problems:problems()});
      const modes = () => nativeModeControls(deliveryState(), autoControlBusy(), !!lastBinding, t);
      const autoStatus = () => nativeAutoNotice(deliveryState(), deliveryState().autoNotice, t);
      const inboxContent=()=> <>
        <div role="group" aria-label={modes().label} style={{display:'flex',gap:'8px','align-items':'center'}}>
          <button type="button" disabled={modes().manual.disabled} aria-pressed={modes().manual.pressed}
            onClick={()=>{if(deliveryState().auto||autoControlBusy())void setAuto(false);}}
            style={nativeButtonStyle(modes().manual.pressed)}>{modes().manual.label}</button>
          <button type="button" disabled={modes().automatic.disabled} aria-pressed={modes().automatic.pressed}
            onClick={()=>{if(!deliveryState().auto&&!autoControlBusy())void setAuto(true);}}
            style={nativeButtonStyle(modes().automatic.pressed)}>{modes().automatic.label}</button>
        </div>
        <small style={mutedStyle}>{t('deliveryHelp')}</small>
        <Show when={autoStatus()}><small role="status">{autoStatus()}</small></Show>
        <Show when={deliveryNotice()}><small role="status">{deliveryNotice()}</small></Show>
{loading()?<ctx.ui.Loader/>:null}{failed()?<div role="alert">{t('failure')}</div>:null}
        <section style={{ display: 'flex', 'flex-direction': 'column', gap: '8px' }}>
          <h3 style={{ margin: '0', 'font-size': '12px', 'text-transform': 'uppercase' }}>{t('waiting')} · {groups().waiting.length + (data().remaining || 0)}</h3>
          <Show when={!loading() && groups().waiting.length === 0 && !failed()}><span style={mutedStyle}>{t('empty')}</span></Show>
          <For each={groups().waiting}>{message => <Card message={message} />}</For>
        </section>
        <Show when={groups().recent.length > 0}>
          <section style={{ display: 'flex', 'flex-direction': 'column', gap: '8px' }}>
            <header style={{ display: 'flex', gap: '8px', 'align-items': 'center', 'justify-content': 'space-between', 'flex-wrap': 'wrap' }}>
              <h3 style={{ margin: '0', 'font-size': '12px', 'text-transform': 'uppercase' }}>{t('recent')} · {groups().recent.length}</h3>
              <div style={{ display: 'flex', gap: '6px' }}>
                <Show when={groups().recent.length > InboxView.defaultRecent}><ctx.ui.Button size="small" onClick={() => setShowOlder(!showOlder())}>{t('older')}{showOlder() ? ' ▴' : ' ▾'}</ctx.ui.Button></Show>
                <ctx.ui.Button size="small" onClick={() => { setShowOlder(false); setFoldGeneration(foldGeneration() + 1); }}>{t('foldRecent')}</ctx.ui.Button>
              </div>
            </header>
            <For each={recent()}>{message => <Card message={message} />}</For>
          </section>
        </Show>
      </>;
      const teamContent=()=> <>{InboxProduct.team(state(),p,{refresh:()=>void refreshMetadata(),space:(space:string)=>{setConfirmation(undefined);setPicked(space);},
        desk:(target:string,space:string)=>setConfirmation({target,space})})}
        <Show when={confirmation()}>{pickedDesk=><div style={cardStyle}><strong>{t('Confirm front desk change')}</strong><small>{pickedDesk().space} → {pickedDesk().target}</small>
          {row(button(t('Confirm'),()=>{void save({action:'front-desk',...pickedDesk(),confirmed:true}).then(ok=>{if(ok)setConfirmation(undefined);});},{disabled:busy()}),button(t('Cancel'),()=>setConfirmation(undefined)))}</div>}</Show>
      </>;
      const settingsContent=()=>InboxProduct.settings(state(),p,{
        rename:(name:string)=>save({action:'rename',name}),summary:(text:string)=>save({action:'summary',text}),
        share:(on:boolean,space:string)=>void save({action:'share',on,space}),
        setName:(name:string,space:string)=>{
          if(!InboxView.validDisplayNameLength(name)){setNotice({text:t('Use at most 64 UTF-8 bytes.'),bad:true});return Promise.resolve(false);}
          return save({action:'set-name',name:InboxView.normalizeDisplayName(name),space});
        },about:t('Agent Msg Delivery · OpenCode · shared full product template'),aboutExtra:()=>muted(t('note')),
      });
      return <section style={{padding:'16px',height:'100%',overflow:'auto','min-width':'0'}}>
        {(()=>InboxProduct.shell(state(),p,{tab:changeTab,inbox:inboxContent,team:teamContent,settings:settingsContent,
          headerActions:()=>button(t('refresh'),()=>{void refreshMailbox();if(activeTab()!=='inbox')void refreshMetadata();},{disabled:loading()||busy()})}))()}
      </section>;
    }
    ctx.add(Panel, { id: 'inbox', region: 'side', width: 360, list: () => [tab], render: () => <View /> });
    ctx.add(Command, () => ({ id: 'open', title: t('open'), run: open }));
    ctx.add(MenuItem, () => ({ id: 'open', menu: 'session.panel', title: t('open'), run: open }));
    ctx.add(ComposerPill, { id: 'inbox-pending', show: input => {
      const count = pendingCount();
      if (!count || failed()) return undefined;
      return { label: t('newMessages', { count }), title: t('title'),
        run: () => ctx.layout.open(`${ctx.id}:inbox`, input.session, { tab: 'select' }) };
    } });
    return () => { ended = true; delivery.dispose(); clearInterval(timer); };
  },
  main(ctx) {
    const mailbox = createMailbox(ctx.options);
    let provider:any;
    const worker=createMainAutoWorker({mailbox,endpoints:ctx.serverEndpoints,windows:ctx.windows,onChange:window=>provider?.changed(window)});
    provider = ctx.provide(Inbox, { state:window=>JSON.stringify(worker.state(window)),list: () => mailbox.list(), read: input => mailbox.read(input),
      team:()=>mailbox.team(),settings:()=>mailbox.settings(),action:input=>mailbox.action(JSON.parse(input)),
      reserve:input=>mailbox.reserve(JSON.parse(input)),finish:input=>mailbox.finish(JSON.parse(input)),auto:input=>mailbox.auto(JSON.parse(input)),
      autoWorker:(input,caller)=>worker.control(input,caller) });
    return async () => { await worker.dispose();provider.dispose(); mailbox.dispose(); };
  },
});
