// Full product composition shared by the original and pull-host adapters.
// Primitives own DOM/Solid/React rendering; adapters own transport and admission.
const InboxProduct = (() => {
  const tabs = ['inbox', 'team', 'settings']
  const text = (value/* @ts : unknown */) => typeof value === 'string' ? value : ''
  const selectedSpace = (team/* @ts : any */, session/* @ts : any */, picked/* @ts : string | null */) => {
    const views = team?.spaces || []
    const rank/* @ts : Record<string, number> */ = { front: 3, shared: 2, reply: 1, local: 0 }
    return views.find((view/* @ts : any */) => view.space === picked) || [...views].sort((a/* @ts : any */, b/* @ts : any */) =>
      (rank[session?.reach?.[b.space]] || 0) - (rank[session?.reach?.[a.space]] || 0))[0]
  }
  const reachLabel = (reach/* @ts : string */) => ({ front: 'Front desk', shared: 'Shared', reply: 'Replies only', local: 'Local only' }/* @ts as Record<string, string> */)[reach] || 'Local only'
  const shell = (state/* @ts : any */, p/* @ts : any */, a/* @ts : any */) => {
    const t = p.t
    return p.stack(
      state.headerAlreadyShown ? null : p.row(p.title(t('Agent Msg Inbox')), a.headerActions?.()),
      p.row(p.address(text(state.session?.name) + (state.space ? '@' + state.space.device + ' · ' + state.space.space : '')), p.badge(t(reachLabel(state.space ? state.session?.reach?.[state.space.space] : state.session?.visibility)))),
      p.nav(tabs.map(tab => p.button(t({ inbox: 'Inbox', team: 'Team', settings: 'Settings' }[tab] || tab) + (tab === 'inbox' && state.waiting ? ' · ' + state.waiting : ''), () => a.tab(tab), { primary: state.tab === tab, pressed: state.tab === tab }))),
      state.notice ? p.feedback(state.notice) : null,
      state.tab === 'inbox' ? a.inbox() : state.tab === 'team' ? a.team() : a.settings(),
    )
  }
  const team = (state/* @ts : any */, p/* @ts : any */, a/* @ts : any */) => {
    const t = p.t, view = state.team, space = state.space
    const controls = p.row(p.button(t('Refresh'), a.refresh, { disabled: state.loading }), state.loading ? p.muted(t('Reading the team…')) : null)
    if (!view) return p.stack(controls, state.error ? p.warning(state.error) : p.muted(t('Reading the team…')))
    const omitted = view.omitted || {}
    const omittedCount = ['sessions', 'machines', 'local'].reduce((total, key) => total + (Number.isSafeInteger(omitted[key]) ? omitted[key] : 0), 0)
    const truncation = view.truncated ? p.muted(t('Team view truncated') + (omittedCount ? ' · ' + omittedCount : '')) : null
    if (!space) return p.stack(controls, truncation, state.error ? p.warning(state.error) : null,
      p.muted(t('Not on a relay: only local sessions can message each other.')),
      p.section(t('This machine'), (view.local || []).map((s/* @ts : any */) => p.row(p.address(s.name), p.muted(s.host + (s.pending ? ' · ' + s.pending : ''))))))
    const desk = view.desks?.[space.space] || view.desk
    const holder = desk ? desk.name : view.frontDesk
    const canDesk = state.capabilities?.frontDesk === true
    const shared = (view.local || []).filter((s/* @ts : any */) => (s.reach?.[space.space] ?? s.visibility) === 'shared').map((s/* @ts : any */) => s.name).join(' · ') || t('none')
    return p.stack(controls, truncation,
      state.error ? p.warning(state.error) : null,
      view.spaces.length > 1 ? p.select(t('Space'), space.space, view.spaces.map((s/* @ts : any */) => ({ value: s.space, label: s.space })), a.space) : null,
      p.section(t('This machine') + ' · ' + space.device, [
        p.row(p.address('@' + space.device + ' → ' + (holder || t('no one'))), p.badge(space.me?.role || 'member')),
        canDesk ? p.row(p.button(t('Use this session'), () => a.desk(state.session.id, space.space), { disabled: state.busy }),
          p.button(t('No one'), () => a.desk('none', space.space), { disabled: state.busy }), p.button(t('Use machine default'), () => a.desk('default', space.space), { disabled: state.busy })) : null,
        p.muted(t('Shared here') + ': ' + shared),
      ]),
      p.section(t('Other machines'), (space.machines || []).filter((m/* @ts : any */) => !m.me).map((m/* @ts : any */) => p.card([
        p.row(p.strong(m.displayName || m.name), p.badge(m.role || 'member')),
        p.address(m.name),
        ...(m.sessions?.length ? m.sessions.map((s/* @ts : any */) => p.row(p.address(s.name + '@' + m.name), p.muted((s.front ? t('Front desk') + ' · ' : '') + (s.summary || '')))) : [p.muted(t('Nothing shared yet'))]),
      ]))), space.relayError ? p.warning(space.relayError) : null,
      a.management?.(space) || null,
    )
  }
  const settings = (state/* @ts : any */, p/* @ts : any */, a/* @ts : any */) => {
    const t = p.t, s = state.session || {}, c = state.capabilities || {}, spaces = state.team?.spaces || []
    const field = (key/* @ts : string */, label/* @ts : string */, value/* @ts : string */, help/* @ts : string */, allowed/* @ts : boolean */, save/* @ts : any */) =>
      allowed ? p.field(key, t(label), value, t(help), save, state.busy) : p.stack(p.strong(t(label)), p.address(value || '—'))
    return p.stack(
      p.section(t('This session'), [p.card([
        field('name', 'Name', text(s.name), '2–32 lowercase letters, digits or dashes.', c.rename === true, a.rename),
        field('summary', 'What it works on', text(s.summary), 'One line shown next to the session. Empty clears it.', c.summary === true, a.summary),
        p.section(t('Who can reach it'), spaces.map((space/* @ts : any */) => {
          const reach = s.reach?.[space.space] || 'local', on = reach === 'shared' || reach === 'front'
          return p.row(p.strong(space.space), c.share ? p.button(t('Local only'), () => a.share(false, space.space), { primary: !on, disabled: state.busy }) : null,
            c.share ? p.button(t('Shared'), () => a.share(true, space.space), { primary: on, disabled: state.busy }) : null, p.muted(t(reachLabel(reach))))
        })), p.muted(t('Each space sees only sessions shared in it. Change the front desk in Team.')),
      ])]),
      spaces.length ? p.section(t('This machine'), spaces.map((space/* @ts : any */) => field('display@' + space.space, 'Display name', text(space.me?.displayName),
        'Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.', c.setName === true, (name/* @ts : string */) => a.setName(name, space.space)))) : null,
      p.section(t('Problems'), state.problems?.length ? state.problems.map((problem/* @ts : any */) => p.card([p.strong(problem.title), p.muted(problem.detail)])) : [p.muted(t('No problems so far.'))]),
      p.section(t('About'), [p.muted(a.about), p.muted(c.delivery ? t('Messages wait for Deliver unless Auto is enabled.') : t('Message delivery and Auto are unavailable in this host.')), a.aboutExtra?.()]),
    )
  }
  return { tabs, selectedSpace, reachLabel, shell, team, settings }
})()
