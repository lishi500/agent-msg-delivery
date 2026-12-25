// Shared Web composition, independent of DOM, React, host state or transport.
// Each adapter supplies its own primitives and event-handling card/actions.
const InboxTemplate = (() => {
  const renderCardHeader = (message, { stack, sender, metadata, formatTime, translate = key => key }) => {
    const name = InboxView.senderLabel(message, translate('Unknown sender'))
    const source = InboxView.source(message)
    const parts = [formatTime(message.receivedAt)]
    if (source) parts.push(`${translate('Machine')}: ${source.device}`)
    if (message.origin?.space?.trim()) parts.push(`${translate('Space')}: ${message.origin.space}`)
    return stack(sender(name), metadata(parts.filter(Boolean).join(' · '), source))
  }

  // Always show Waiting, then the optional host slot, then nonempty Recent.
  // Keep original message objects for delivery; the template only chooses what to render.
  const renderInboxSections = (snapshot, { showOlder, section, waitingCard, recentCard,
    empty, recentControls, betweenSections = null, waitingLimit, translate = key => key,
    showZeroWaiting = true }) => {
    const { waiting, recent } = InboxView.groups(snapshot)
    const visibleWaiting = waitingLimit === undefined ? waiting : waiting.slice(0, waitingLimit)
    const visibleRecent = InboxView.visibleRecent(recent, showOlder)
    const olderCount = Math.max(0, Math.min(recent.length, InboxView.maxRecent) - InboxView.defaultRecent)
    const nodes = [section(translate('Waiting') + (waiting.length || showZeroWaiting ? ' · ' + waiting.length : ''),
      waiting.length ? visibleWaiting.map(waitingCard) : empty())]
    if (betweenSections != null) nodes.push(betweenSections)
    if (recent.length) nodes.push(section(translate('Recent') + ' · ' + recent.length,
      visibleRecent.map(recentCard), recentControls?.(olderCount, recent)))
    return nodes
  }
  return { renderCardHeader, renderInboxSections }
})()
