/** Agent Msg Inbox browser module. No build step: React comes from the DSH client. */
window.__ModuleLoader__.load({
  id: 'dsh-agent-inbox',
  factory: require => {
    const React = require('react'), h = React.createElement
    const BASE = '/plugins/agent-inbox', TAB_ID = 'dsh-agent-inbox/inbox'
    const DONE = { submitted: 'Delivered', unknown: 'Result unknown · not sent again', dismissed: 'Ignored · not sent' }
    const CSS = `
.dai-pane{padding:16px;display:flex;flex-direction:column;gap:16px;font-size:13px;color:var(--dsw-alias-label-primary);min-width:0}
.dai-row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;min-width:0}.dai-between{justify-content:space-between}
.dai-stack{display:flex;flex-direction:column;gap:8px;min-width:0}.dai-muted{color:var(--dsw-alias-label-tertiary);font-size:12px}
.dai-warn{border-left:3px solid var(--dsw-alias-label-primary);padding-left:10px;overflow-wrap:anywhere}
.dai-card{border:1px solid var(--dsw-alias-border-l2);border-radius:10px;padding:12px;display:flex;flex-direction:column;gap:8px;overflow-wrap:anywhere}
.dai-card.dai-new{border-color:var(--dsw-alias-label-primary)}
.dai-folded{background:var(--dsw-alias-interactive-bg-hover);border-radius:8px;padding:6px 8px;display:flex;gap:6px;align-items:center;flex-wrap:wrap;min-width:0}
.dai-folded>.dai-message-head{flex:1 1 8rem}
.dai-message-head{min-width:0;max-width:100%;display:flex;flex-direction:column;gap:3px}
.dai-sender,.dai-preview{min-width:0;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;text-align:start}
.dai-message-meta{min-width:0;overflow-wrap:anywhere;text-align:start}
.dai-btn{font:inherit;font-size:12px;padding:5px 10px;border-radius:7px;border:1px solid var(--dsw-alias-border-l2);background:transparent;color:inherit;cursor:pointer;min-height:28px}
.dai-btn:hover,.dai-link:hover{background:var(--dsw-alias-interactive-bg-hover)}
.dai-btn.dai-primary{background:var(--dsw-alias-label-primary);color:var(--dsw-alias-label-primary-foreground)}
.dai-btn[disabled]{opacity:.45;cursor:default}.dai-link{font:inherit;font-size:12px;border:none;background:transparent;color:inherit;cursor:pointer;padding:4px;border-radius:4px}
.dai-btn:focus-visible,.dai-link:focus-visible,.dai-input:focus-visible{outline:2px solid var(--dsw-alias-label-primary);outline-offset:2px}
.dai-pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:0;font:12px ui-monospace,monospace;max-height:320px;overflow:auto;border:1px solid var(--dsw-alias-border-l2);border-radius:6px;padding:8px}
.dai-band{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:4px 10px;margin:0 0 6px;border-radius:8px;background:var(--dsw-alias-interactive-bg-hover);font-size:12px}
.dai-h{font-weight:600;font-size:12px;letter-spacing:.04em;text-transform:uppercase;margin:0}.dai-title{font-size:16px;margin:0}
.dai-input{font:inherit;font-size:12px;padding:6px 8px;border-radius:6px;border:1px solid var(--dsw-alias-border-l2);background:transparent;color:inherit;min-width:0;max-width:100%;flex:1}
.dai-empty{border:1px dashed var(--dsw-alias-border-l2);border-radius:10px;padding:24px 12px;text-align:center}
.dai-address{font:12px ui-monospace,monospace;overflow-wrap:anywhere}.dai-tabs{border-bottom:1px solid var(--dsw-alias-border-l2);padding-bottom:8px}
.dai-badge{font-size:11px;padding:2px 6px;border:1px solid var(--dsw-alias-border-l2);border-radius:5px}
`
    // BEGIN GENERATED: inbox-i18n
    // Source: ui/templates/inbox-i18n.js — regenerate with python3 ui/build.py.
    // Shared UI string lookup. This file is a build input, not a runtime dependency.
    const InboxI18n = (() => {


      const data = JSON.parse(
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
        "      \"dsh\": {" +
        "        \"2–32 lowercase letters, digits or dashes.\": \"2–32 lowercase letters, digits or dashes.\"," +
        "        \"Action failed\": \"Action failed\"," +
        "        \"Admin invite copied\": \"Admin invite copied\"," +
        "        \"Agent Msg Inbox\": \"Agent Msg Inbox\"," +
        "        \"Auto delivers every addressed message, including those waiting now, until you switch to Manual. Unaddressed and restored messages still need a click.\": \"Auto delivers every addressed message, including those waiting now, until you switch to Manual. Unaddressed and restored messages still need a click.\"," +
        "        \"Change\": \"Change\"," +
        "        \"Checks messages every 3 seconds; team every 30 seconds while open.\": \"Checks messages every 3 seconds; team every 30 seconds while open.\"," +
        "        \"Clear\": \"Clear\"," +
        "        \"Copy again\": \"Copy again\"," +
        "        \"Copy failed; select and copy the text below.\": \"Copy failed; select and copy the text below.\"," +
        "        \"Copying did not work here; copy the invite by hand:\": \"Copying did not work here; copy the invite by hand:\"," +
        "        \"Delivering…\": \"Delivering…\"," +
        "        \"Dismiss\": \"Dismiss\"," +
        "        \"Display name\": \"Display name\"," +
        "        \"Display name exceeds 64 UTF-8 bytes.\": \"Display name exceeds 64 UTF-8 bytes.\"," +
        "        \"Done\": \"Done\"," +
        "        \"Each message waits for your Deliver.\": \"Each message waits for your Deliver.\"," +
        "        \"Each space sees only sessions shared in it. Change the front desk in Team.\": \"Each space sees only sessions shared in it. Change the front desk in Team.\"," +
        "        \"HTTPS or localhost HTTP required\": \"HTTPS or localhost HTTP required\"," +
        "        \"Ignore\": \"Ignore\"," +
        "        \"Ignored · not sent\": \"Ignored · not sent\"," +
        "        \"Inbox unavailable\": \"Inbox unavailable\"," +
        "        \"Invite\": \"Invite\"," +
        "        \"Invite an admin\": \"Invite an admin\"," +
        "        \"Invite copied\": \"Invite copied\"," +
        "        \"Loading inbox…\": \"Loading inbox…\"," +
        "        \"Loading…\": \"Loading…\"," +
        "        \"Machine\": \"Machine\"," +
        "        \"Make admin\": \"Make admin\"," +
        "        \"Make member\": \"Make member\"," +
        "        \"Making an invite…\": \"Making an invite…\"," +
        "        \"Manage\": \"Manage\"," +
        "        \"Messages from other agents for this session\": \"Messages from other agents for this session\"," +
        "        \"Messages go in as they arrive.\": \"Messages go in as they arrive.\"," +
        "        \"More waiting for other sessions\": \"More waiting for other sessions\"," +
        "        \"Name\": \"Name\"," +
        "        \"No invite made\": \"No invite made\"," +
        "        \"No messages waiting\": \"No messages waiting\"," +
        "        \"No one (messages appear in every session)\": \"No one (messages appear in every session)\"," +
        "        \"No one has joined yet.\": \"No one has joined yet.\"," +
        "        \"Not addressed to a session · choose where to deliver it.\": \"Not addressed to a session · choose where to deliver it.\"," +
        "        \"Not on a relay: only local sessions can message each other.\": \"Not on a relay: only local sessions can message each other.\"," +
        "        \"Nothing is delivered until the inbox can be read again.\": \"Nothing is delivered until the inbox can be read again.\"," +
        "        \"One line shown next to the session. Empty clears it.\": \"One line shown next to the session. Empty clears it.\"," +
        "        \"Open a session to see its inbox.\": \"Open a session to see its inbox.\"," +
        "        \"Open inbox\": \"Open inbox\"," +
        "        \"Open relay page\": \"Open relay page\"," +
        "        \"Open the web page\": \"Open the web page\"," +
        "        \"Other machines\": \"Other machines\"," +
        "        \"Preview cut at 64 KB\": \"Preview cut at 64 KB\"," +
        "        \"Queued, but delivery status could not be saved. Do not resend.\": \"Queued, but delivery status could not be saved. Do not resend.\"," +
        "        \"Remove\": \"Remove\"," +
        "        \"Remove this machine? It will need a new invite to return.\": \"Remove this machine? It will need a new invite to return.\"," +
        "        \"Remove…\": \"Remove…\"," +
        "        \"Replace the current front desk? Its previous session will be notified.\": \"Replace the current front desk? Its previous session will be notified.\"," +
        "        \"Result unknown · not sent again\": \"Result unknown · not sent again\"," +
        "        \"Saved locally; remote publication is pending.\": \"Saved locally; remote publication is pending.\"," +
        "        \"See Team\": \"See Team\"," +
        "        \"Send it privately to the other computer or teammate; they paste it to their coding agent. Works once, for 24 hours.\": \"Send it privately to the other computer or teammate; they paste it to their coding agent. Works once, for 24 hours.\"," +
        "        \"Sent to this machine’s front desk\": \"Sent to this machine’s front desk\"," +
        "        \"Show in folder\": \"Show in folder\"," +
        "        \"Shown next to this machine’s address; empty clears it. Limit: 64 UTF-8 bytes.\": \"Shown next to this machine’s address; empty clears it. Limit: 64 UTF-8 bytes.\"," +
        "        \"Team unavailable\": \"Team unavailable\"," +
        "        \"To join a team, paste an invite to your coding agent.\": \"To join a team, paste an invite to your coding agent.\"," +
        "        \"Turn on Auto\": \"Turn on Auto\"," +
        "        \"Unavailable\": \"Unavailable\"," +
        "        \"Undo\": \"Undo\"," +
        "        \"Unknown sender\": \"Unknown sender\"," +
        "        \"Waiting\": \"Waiting\"," +
        "        \"Who can reach it\": \"Who can reach it\"," +
        "        \"online\": \"online\"," +
        "        \"unknown error\": \"unknown error\"" +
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
        "      \"dsh\": {" +
        "        \"2–32 lowercase letters, digits or dashes.\": \"2–32 个小写字母、数字或连字符。\"," +
        "        \"Action failed\": \"操作失败\"," +
        "        \"Admin invite copied\": \"管理员邀请已复制\"," +
        "        \"Agent Msg Inbox\": \"鸿雁\"," +
        "        \"Auto delivers every addressed message, including those waiting now, until you switch to Manual. Unaddressed and restored messages still need a click.\": \"自动投递会将发给本会话的所有消息（含当前待投递消息）送入聊天，直到切回手动。无收件人及撤销忽略的消息仍需手动投递。\"," +
        "        \"Change\": \"更换\"," +
        "        \"Checks messages every 3 seconds; team every 30 seconds while open.\": \"每 3 秒检查消息；团队页面打开时每 30 秒刷新。\"," +
        "        \"Clear\": \"清空\"," +
        "        \"Copy again\": \"再复制一次\"," +
        "        \"Copy failed; select and copy the text below.\": \"复制失败；请选中下方文本手动复制。\"," +
        "        \"Copying did not work here; copy the invite by hand:\": \"这里无法自动复制，请手动复制下面的邀请：\"," +
        "        \"Delivering…\": \"投递中…\"," +
        "        \"Dismiss\": \"关闭提示\"," +
        "        \"Display name\": \"机器显示名称\"," +
        "        \"Display name exceeds 64 UTF-8 bytes.\": \"显示名称超过 64 个 UTF-8 字节。\"," +
        "        \"Done\": \"完成\"," +
        "        \"Each message waits for your Deliver.\": \"每条消息等待你点击投递。\"," +
        "        \"Each space sees only sessions shared in it. Change the front desk in Team.\": \"每个空间仅可见在其中共享的会话；前台可在团队页更换。\"," +
        "        \"HTTPS or localhost HTTP required\": \"需要 HTTPS 或 localhost HTTP\"," +
        "        \"Ignore\": \"忽略\"," +
        "        \"Ignored · not sent\": \"已忽略 · 未投递\"," +
        "        \"Inbox unavailable\": \"收件箱不可用\"," +
        "        \"Invite\": \"邀请成员\"," +
        "        \"Invite an admin\": \"邀请管理员\"," +
        "        \"Invite copied\": \"邀请已复制\"," +
        "        \"Loading inbox…\": \"正在读取收件箱…\"," +
        "        \"Loading…\": \"加载中…\"," +
        "        \"Machine\": \"机器\"," +
        "        \"Make admin\": \"设为管理员\"," +
        "        \"Make member\": \"设为成员\"," +
        "        \"Making an invite…\": \"正在生成邀请…\"," +
        "        \"Manage\": \"管理\"," +
        "        \"Messages from other agents for this session\": \"其他 Agent 发给本会话的消息\"," +
        "        \"Messages go in as they arrive.\": \"消息到达后自动进入当前会话。\"," +
        "        \"More waiting for other sessions\": \"其他会话还有待投递消息\"," +
        "        \"Name\": \"会话名称\"," +
        "        \"No invite made\": \"没有生成邀请\"," +
        "        \"No messages waiting\": \"没有待投递消息\"," +
        "        \"No one (messages appear in every session)\": \"无人（消息在所有会话中显示）\"," +
        "        \"No one has joined yet.\": \"尚无其他机器加入。\"," +
        "        \"Not addressed to a session · choose where to deliver it.\": \"未指定收件人 · 请在应接收它的会话中投递。\"," +
        "        \"Not on a relay: only local sessions can message each other.\": \"尚未加入中继：只能与本机会话通信。\"," +
        "        \"Nothing is delivered until the inbox can be read again.\": \"恢复读取收件箱前不会投递消息。\"," +
        "        \"One line shown next to the session. Empty clears it.\": \"显示在会话旁的一句话介绍，留空可清除。\"," +
        "        \"Open a session to see its inbox.\": \"打开一个会话查看收件箱。\"," +
        "        \"Open inbox\": \"打开收件箱\"," +
        "        \"Open relay page\": \"打开中继页面\"," +
        "        \"Open the web page\": \"获取中继网页链接\"," +
        "        \"Other machines\": \"其他机器\"," +
        "        \"Preview cut at 64 KB\": \"预览截断于 64 KB\"," +
        "        \"Queued, but delivery status could not be saved. Do not resend.\": \"已进入会话队列，但投递状态保存失败。请勿重发。\"," +
        "        \"Remove\": \"移除\"," +
        "        \"Remove this machine? It will need a new invite to return.\": \"移除此机器？它需要新的邀请才能重新加入。\"," +
        "        \"Remove…\": \"移除…\"," +
        "        \"Replace the current front desk? Its previous session will be notified.\": \"替换当前前台？原前台会话将收到通知。\"," +
        "        \"Result unknown · not sent again\": \"结果未知 · 不会重发\"," +
        "        \"Saved locally; remote publication is pending.\": \"本机已保存；远端尚待同步。\"," +
        "        \"See Team\": \"查看团队\"," +
        "        \"Send it privately to the other computer or teammate; they paste it to their coding agent. Works once, for 24 hours.\": \"请私下发给另一台电脑或同事，由对方贴给自己的编程 Agent。只能用一次，24 小时内有效。\"," +
        "        \"Sent to this machine’s front desk\": \"发给本机前台\"," +
        "        \"Show in folder\": \"在文件夹中显示\"," +
        "        \"Shown next to this machine’s address; empty clears it. Limit: 64 UTF-8 bytes.\": \"显示在本机地址旁，留空可清除。上限为 64 个 UTF-8 字节。\"," +
        "        \"Team unavailable\": \"团队信息不可用\"," +
        "        \"To join a team, paste an invite to your coding agent.\": \"将邀请码发给你的编程 Agent，即可加入团队。\"," +
        "        \"Turn on Auto\": \"开启自动投递\"," +
        "        \"Unavailable\": \"不可用\"," +
        "        \"Undo\": \"撤销忽略\"," +
        "        \"Unknown sender\": \"未知发送者\"," +
        "        \"Waiting\": \"待投递\"," +
        "        \"Who can reach it\": \"谁可以联系它\"," +
        "        \"online\": \"在线\"," +
        "        \"unknown error\": \"未知错误\"" +
        "      }" +
        "    }," +
        "    \"label\": \"简体中文\"" +
        "  }" +
        "}"
      )
      const owns = (object, key) =>
        Object.prototype.hasOwnProperty.call(object, key)
      const locales = () => Object.keys(data).map(id => ({ id, label: data[id].label }))
      const ids = Object.keys(data)
      const canonical = (tag) => {
        // baseName removes Unicode extensions without stripping script or region.
        try { return new Intl.Locale(tag).baseName.toLowerCase() }
        catch (_) { return '' }
      }
      const fullTag = (tag) => {
        try { return new Intl.Locale(tag).toString().toLowerCase() }
        catch (_) { return '' }
      }
      const tags = new Map(ids.map(id => [fullTag(id), id]))
      const resolve = (requested) => {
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
      const read = (locale, namespace) => {
        if (!owns(data, locale)) return undefined
        const catalogs = data[locale].catalogs
        return owns(catalogs, namespace) ? catalogs[namespace] : undefined
      }
      const t = (locale, key,
        params = undefined, namespace = 'common') => {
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
    const localeNamespace = 'agentInbox'
    function createLocaleBinding(native) {
      const {'zh-CN': chinese, ...locales} = InboxI18n.catalog('dsh')
      // DSH's built-in Chinese language id is zh; authored packs use BCP 47 tags.
      const dictionaries = {...locales, zh:chinese ?? locales.zh ?? locales.en}
      const isKey = key => Object.hasOwn(dictionaries.en ?? {}, key)
      const english = key => isKey(key) ? dictionaries.en[key] : key
      if (!native?.locale) return {translate:english,subscribe:() => () => {},snapshot:() => null}
      const locale = native.locale, bound = locale.bind(localeNamespace)
      native.effect(() => locale.register(localeNamespace,dictionaries),'agent-inbox: locale')
      // Raw backend details are not locale keys and must stay as received.
      return {translate:(key,params) => isKey(key) ? bound(key,params) : key,subscribe:fn => locale.subscribe(fn),snapshot:() => locale.getSnapshot()}
    }
    const LocaleContext = React.createContext(x => x), useText = () => React.useContext(LocaleContext)
    function Localized({binding,children}) {
      const snapshot = React.useSyncExternalStore(binding.subscribe,binding.snapshot)
      // Native bind returns a stable function. Change the context value when its snapshot changes.
      const translate = React.useMemo(() => (key,params) => binding.translate(key,params), [binding,snapshot])
      return h(LocaleContext.Provider,{value:translate},children)
    }
    const time = t => new Date(t * 1000).toLocaleTimeString()
    const why = r => r.refused || r.error || r.detail || 'unknown error'
    const reachLabel = v => ({front:'Front desk',shared:'Shared',reply:'Replies only',local:'Local only'}[v] || 'Local only')
    // BEGIN GENERATED: inbox-model
    // Source: ui/templates/inbox-model.js — regenerate with python3 ui/build.py.
    // Pure view policy shared by Web and Claude. Type annotations marked `@ts` are
    // emitted only into the TypeScript target by build.py.
    const InboxView = (() => {



      const defaultRecent = 3
      const maxRecent = 30
      const isFinished = (message) =>
        message.status === 'submitted' || message.status === 'unknown' || message.status === 'dismissed'
      const clean = (value) => typeof value === 'string' ? value.trim() : ''
      const source = (message) => {
        const origin = message.origin
        const device = origin?.device
        return device && device.trim() && device !== 'relay' ? origin : null
      }
      const compact = (value, limit) => {
        const points = Array.from(value)
        return points.length > limit ? points.slice(0, limit - 1).join('') + '…' : value
      }
      const senderLabel = (message, fallback = 'Unknown sender') => {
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
      const sourceLabel = (origin, translate = key => key) => {
        const space = clean(origin?.space)
        return origin ? translate('Other machine') + (space ? ' · ' + compact(space, 16) : '') : ''
      }
      const groups = (snapshot) => {
        const all = [...(snapshot?.messages || []), ...(snapshot?.unaddressed || [])]
        const ascending = (a, b) => (a.seq ?? 0) - (b.seq ?? 0)
        return {
          waiting: all.filter(message => !isFinished(message)).sort(ascending),
          recent: all.filter(isFinished).sort((a, b) => ascending(b, a)),
        }
      }
      const visibleRecent = (recent, showOlder = false) =>
        recent.slice(0, showOlder ? maxRecent : defaultRecent)
      const normalizeDisplayName = (value) => value.trim().replace(/\s+/gu, ' ')
      const displayNameBytes = 64
      const validDisplayNameLength = (value) =>
        new TextEncoder().encode(normalizeDisplayName(value)).length <= displayNameBytes

      return { defaultRecent, maxRecent, isFinished, source, sourceLabel, senderLabel, groups, visibleRecent,
        displayNameBytes, normalizeDisplayName, validDisplayNameLength }
    })()
    // END GENERATED: inbox-model
    // BEGIN GENERATED: inbox-template
    // Source: ui/templates/inbox-template.js — regenerate with python3 ui/build.py.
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
    // END GENERATED: inbox-template
    const { groups, senderLabel: displaySender, normalizeDisplayName, validDisplayNameLength } = InboxView
    const remote = m => InboxView.source(m) || undefined
    function MessageHead({m}) {
      const t = useText()
      return InboxTemplate.renderCardHeader(m, {
        stack: (name, meta) => h('div',{className:'dai-message-head'},name,meta),
        sender: name => h('bdi',{className:'dai-sender',title:name},h('b',null,name)),
        metadata: text => h('div',{className:'dai-muted dai-message-meta'},text),
        formatTime: time, translate: t,
      })
    }
    const deskValue = desk => desk?.source === 'default' ? 'default' : desk?.source === 'none' ? '' : desk?.threadId || ''
    function selectedSpace(team, snap, picked) {
      const rank = {front:3,shared:2,reply:1,local:0}, spaces = team?.spaces || []
      return spaces.find(s => s.space === picked) || [...spaces].sort((a,b) => (rank[snap?.session.reach?.[b.space]] || 0)-(rank[snap?.session.reach?.[a.space]] || 0))[0]
    }
    function safeRelayUrl(url) {
      const u = url instanceof URL ? url : new URL(url)
      return !u.username && !u.password && (u.protocol === 'https:' || (u.protocol === 'http:' && ['localhost','127.0.0.1','[::1]'].includes(u.hostname)))
    }
    async function request(url, body) {
      const res = await fetch(url, { credentials:'same-origin', cache:'no-store', ...(body === undefined ? {} : {method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)}) })
      if (!res.ok) throw new Error('HTTP ' + res.status)
      return res.json()
    }
    /** Generation guards every response, including A -> B -> A. Team requests never block inbox polling. */
    function createInbox() {
      let sid, generation = 0, modeRevision = 0, teamRevision = 0, timer, stopped = false, pollToken, teamToken, teamQueued = false
      let state = {sessionId:undefined,snap:undefined,team:undefined,tab:'inbox',problems:[],notice:undefined,pending:0,modePending:0,manualPending:0}
      const listeners = new Set(), inFlight = new Set()
      const emit = patch => { if (!stopped) {state = {...state,...patch}; listeners.forEach(fn => fn())} }
      // A warning about a failed read goes away when that read works again; others stay until dismissed.
      const withoutWarning = title => state.notice?.failedRead === title ? {notice:undefined} : {}
      const report = (title,detail,failedRead) => {
        const problems = [...state.problems], prev = problems[0]
        if (prev && prev.title === title && prev.detail === detail) problems[0] = {...prev,count:prev.count+1,at:Date.now()}
        else problems.unshift({title,detail,count:1,at:Date.now()})
        emit({notice:{bad:true,title,detail,failedRead:failedRead ? title : undefined},problems:problems.slice(0,30)})
      }
      const refreshTeam = async () => {
        if (!sid || stopped) return
        if (teamToken === generation) {teamQueued = true;return}
        const g = generation, revision = teamRevision, session = sid; teamToken = g; emit({teamLoading:true})
        try {
          const r = await request(BASE + '/team?session=' + encodeURIComponent(session))
          if (g !== generation || revision !== teamRevision || stopped) return
          if (!r.ok) throw new Error(why(r))
          emit({team:r.team,teamError:undefined,teamAt:Date.now(),...withoutWarning('Team unavailable')})
        } catch (e) {if (g === generation && revision === teamRevision && !stopped) {emit({teamError:String(e),teamAt:Date.now()});report('Team unavailable',String(e),true)}}
        finally {if (teamToken === g) {teamToken = undefined;if (g === generation) {emit({teamLoading:false});if (teamQueued) {teamQueued = false;void refreshTeam()}}}}
      }
      const poll = async () => {
        if (!sid || stopped || pollToken === generation) return
        const g = generation, revision = modeRevision, session = sid; pollToken = g
        const modeCurrent = () => g === generation && revision === modeRevision && !state.modePending && !stopped
        try {
          const r = await request(BASE + '/snapshot?session=' + encodeURIComponent(session))
          if (g !== generation || stopped || revision !== modeRevision) return
          if (!r.ok) throw new Error(why(r))
          emit({snap:r.snap,error:undefined,...withoutWarning('Inbox unavailable')})
          if (modeCurrent() && r.snap.auto?.state === 'active') {
            const due = r.snap.messages.filter(m => m.status === 'pending' && !m.noAuto && m.seq > r.snap.auto.cutoff).sort((a,b) => a.seq-b.seq)
            for (const m of due) {if (!modeCurrent()) break;await deliver(m,'auto',r.snap.auto.epoch)}
          }
        } catch (e) {if (g === generation && !stopped) {emit({error:String(e)});report('Inbox unavailable',String(e),true)}}
        finally {if (pollToken === g) pollToken = undefined}
      }
      const action = async (body,success) => {
        if (!sid || stopped) return {ok:false,refused:'missing session'}
        const g = generation, session = sid, manual = body.action === 'auto-off', mode = manual || body.action === 'auto-on'
        if (mode) modeRevision++
        emit({pending:state.pending+1,modePending:state.modePending+Number(mode),manualPending:state.manualPending+Number(manual)})
        let r
        try {
          r = await request(BASE + '/action',{...body,session})
          if (g !== generation || stopped) return {ok:false,stale:true}
          if (!r.ok) report('Action failed',why(r))
          else if (r.recorded === false) report('Action failed','Queued, but delivery status could not be saved. Do not resend.')
          else if (r.published === false && (state.snap?.spaces?.length || state.team?.joined)) emit({notice:{bad:false,title:'Saved locally; remote publication is pending.'}})
          else if (success) emit({notice:{bad:false,title:success}})
        } catch (e) {r = {ok:false,error:String(e)};if (g === generation && !stopped) report('Action failed',String(e))}
        finally {if (g === generation && !stopped) {emit({pending:Math.max(0,state.pending-1),modePending:state.modePending-Number(mode),manualPending:state.manualPending-Number(manual)});void poll()}}
        if (r.ok && !['deliver','dismiss','restore','auto-on','auto-off','attachment','reveal','web'].includes(body.action)) {teamRevision++;void refreshTeam()}
        return r
      }
      const deliver = async (m,mode,epoch) => {
        const key = sid + ':' + m.id
        if (!sid || stopped || state.error || inFlight.has(key) || (mode === 'auto' && state.modePending)) return
        const g = generation; inFlight.add(key);emit({})
        try {return await action({action:'deliver',id:m.id,mode,...(mode === 'auto' ? {epoch} : {})},'Delivered')}
        finally {inFlight.delete(key);if (g === generation) emit({})}
      }
      return {
        getSnapshot:() => state,subscribe:fn => {listeners.add(fn);return () => listeners.delete(fn)},busy:id => inFlight.has(sid + ':' + id),
        action,deliver,refreshTeam,readFile:(m,index) => action({action:'attachment',id:m.id,index}),
        setSession(session) {if (sid === session) return;sid = session;generation++;teamRevision++;teamQueued = false;emit({sessionId:sid,snap:undefined,team:undefined,teamAt:0,teamError:undefined,teamLoading:false,error:undefined,notice:undefined,problems:[],tab:'inbox',pending:0,modePending:0,manualPending:0});void poll()},
        /** Whether nobody on this machine has seen the panel yet; true once. */
        async introduce() {return !!sid && (await request(BASE + '/action',{action:'introduce',session:sid})).first === true},
        setTab(tab) {emit({tab});if (tab !== 'inbox') void refreshTeam()},
        start() {stopped = false;if (!timer) timer = setInterval(() => {void poll();if (state.tab !== 'inbox' && Date.now()-(state.teamAt || 0) > 30000) void refreshTeam()},3000)},
        stop() {stopped = true;generation++;clearInterval(timer);timer = undefined},
        clearNotice:() => emit({notice:undefined}),clearProblems:() => emit({problems:[]}),report,notify:title => emit({notice:{bad:false,title}}),
      }
    }
    const useInbox = inbox => React.useSyncExternalStore(inbox.subscribe,inbox.getSnapshot)
    function Button({children,primary,...props}) {return h('button',{type:'button',className:'dai-btn' + (primary ? ' dai-primary' : ''),...props},children)}
    function Section({title,children,right}) {return h('section',{className:'dai-stack'},h('div',{className:'dai-row dai-between'},h('h3',{className:'dai-h'},title),right),children)}
    async function copyText(inbox,text) {
      try {await navigator.clipboard.writeText(text);inbox.notify('Copied.');return true}
      catch {inbox.report('Action failed','Copy failed; select and copy the text below.');return false}
    }
    function MessageCard({inbox,m,sid}) {
      const t = useText(), [open,setOpen] = React.useState(false), [unfolded,setUnfolded] = React.useState(false), [files,setFiles] = React.useState({})
      const done = InboxView.isFinished(m), pending = m.status === 'pending', attachments = m.attachments || [], origin = remote(m)
      const disabled = inbox.busy(m.id) || !!inbox.getSnapshot().error
      if (done && !unfolded) return h('div',{className:'dai-folded dai-muted'},
        h('div',{className:'dai-message-head'},h(MessageHead,{m}),h('div',{className:'dai-preview'},t(DONE[m.status]) + ' · ' + (m.preview || '') + (attachments.length ? ' · 📎' + attachments.length : ''))),
         h(Button,{onClick:() => setUnfolded(true),'aria-expanded':false},t('Show message')),
        m.status === 'dismissed' ? h(Button,{disabled,onClick:() => inbox.action({action:'restore',id:m.id})},t('Undo')) : null)
      const toggleFile = async i => {
        if (files[i]) {setFiles(prev => ({...prev,[i]:undefined}));return}
        setFiles(prev => ({...prev,[i]:{loading:true}}))
        const r = await inbox.readFile(m,i)
        setFiles(prev => ({...prev,[i]:r?.ok ? {text:r.file.text,truncated:r.file.truncated} : {error:r ? why(r) : 'Unavailable'}}))
      }
      const longer = (m.body || '').trim() !== (m.preview || '').trim()
      return h('article',{className:'dai-card' + (pending ? ' dai-new' : '')},
        h(MessageHead,{m}),
        origin?.to?.startsWith('@') ? h('div',{className:'dai-muted'},t('Sent to this machine’s front desk') + ' · ' + origin.to) : null,
        !m.to && pending ? h('div',{className:'dai-muted'},t('Not addressed to a session · choose where to deliver it.')) : null,
        done ? h('div',{className:'dai-muted'},t(DONE[m.status])) : m.status === 'submitting' ? h('div',{className:'dai-muted'},t('Delivering…')) : null,
        h('div',{style:{whiteSpace:'pre-wrap'}},open || done || !longer ? m.body : m.preview),
        attachments.length ? h('div',{className:'dai-row'},attachments.map((a,i) => h(Button,{key:i,onClick:() => toggleFile(i),'aria-expanded':!!files[i]},'📎 ' + a.name + ' · ' + (a.size < 1024 ? a.size + ' B' : Math.round(a.size/1024) + ' KB')))) : null,
        attachments.map((a,i) => {const f = files[i];return !f ? null : h('div',{key:'file'+i,className:'dai-stack'},f.loading ? t('Loading…') : f.error ? h('div',{className:'dai-warn'},t(f.error)) : h(React.Fragment,null,
          h('div',{className:'dai-row'},h('b',null,a.name),h(Button,{onClick:() => inbox.action({action:'reveal',id:m.id,index:i})},t('Show in folder'))),h('pre',{className:'dai-pre'},f.text + (f.truncated ? '\n' + t('Preview cut at 64 KB') : ''))))}),
        h('div',{className:'dai-row'},
          pending ? h(Button,{primary:true,disabled,onClick:() => inbox.deliver(m,'manual')},t(inbox.busy(m.id) ? 'Delivering…' : 'Deliver')) : null,
          pending && m.to === sid ? h(Button,{disabled,onClick:() => inbox.action({action:'dismiss',id:m.id})},t('Ignore')) : null,
          m.status === 'dismissed' ? h(Button,{disabled,onClick:() => inbox.action({action:'restore',id:m.id})},t('Undo')) : null,
          done ? h(Button,{onClick:() => copyText(inbox,m.body)},t('Copy text')) : null,
          done || longer ? h(Button,{onClick:() => done ? setUnfolded(false) : setOpen(!open),'aria-expanded':done ? unfolded : open},t(done ? 'Close' : open ? 'Show less' : 'Show all')) : null))
    }
    function InboxTab({inbox,snap,sid}) {
      const t = useText(),[confirmAuto,setConfirmAuto] = React.useState(false),[older,setOlder] = React.useState(false),[fold,setFold] = React.useState(0)
      const auto = snap.auto?.state === 'active', state = inbox.getSnapshot(), elsewhere = (snap.otherSessions || []).reduce((n,s) => n+s.pending,0)
      const setAuto = async on => {const r = await inbox.action({action:on ? 'auto-on' : 'auto-off'},'Saved.');if (r?.ok) setConfirmAuto(false)}
      return h('div',{className:'dai-stack'},
        h('div',{className:'dai-stack'},h('div',{className:'dai-row'},h('span',{className:'dai-muted'},t('delivery.mode')),
          h(Button,{primary:!auto,disabled:!!state.manualPending || (!auto && !state.modePending),'aria-pressed':!auto,onClick:() => (auto || state.modePending) && setAuto(false)},t('delivery.manual')),
          h(Button,{primary:auto,disabled:!!state.pending || !!state.error,'aria-pressed':auto,onClick:() => !auto && setConfirmAuto(true)},t('delivery.auto'))),
          h('div',{className:'dai-muted'},t(auto ? 'Messages go in as they arrive.' : 'Each message waits for your Deliver.')),
          confirmAuto && !auto ? h('div',{className:'dai-card'},t('Auto delivers every addressed message, including those waiting now, until you switch to Manual. Unaddressed and restored messages still need a click.'),
            h('div',{className:'dai-row'},h(Button,{primary:true,disabled:!!state.pending || !!state.error,onClick:() => setAuto(true)},t('Turn on Auto')),h(Button,{onClick:() => setConfirmAuto(false)},t('Cancel')))) : null,
          snap.auto?.pausedReason ? h('div',{className:'dai-warn'},snap.auto.pausedReason) : null),
        ...InboxTemplate.renderInboxSections(snap, {
          showOlder: older, translate: t,
          section: (title, children, right) => h(Section,{title,right},children),
          waitingCard: m => h(MessageCard,{key:m.id,inbox,m,sid}),
          recentCard: m => h(MessageCard,{key:m.id+':'+fold,inbox,m,sid}),
          empty: () => h('div',{className:'dai-empty dai-muted'},t('No messages waiting'),h('div',{className:'dai-address'},snap.session.name)),
          betweenSections: elsewhere ? h('div',{className:'dai-row dai-muted'},elsewhere + ' · ' + t('More waiting for other sessions'),h(Button,{onClick:() => inbox.setTab('team')},t('See Team'))) : null,
          recentControls: count => h('div',{className:'dai-row'},count ? h(Button,{onClick:() => setOlder(!older),'aria-expanded':older},t('Older') + (older ? ' ▴' : ' ▾')) : null,h(Button,{onClick:() => {setOlder(false);setFold(fold+1)}},t('Fold recent'))),
        }))
    }
    function Field({title,value = '',help,save,disabled,machineName = false}) {
      const t = useText(),[text,setText] = React.useState(value),[dirty,setDirty] = React.useState(false)
      React.useEffect(() => {if (!dirty) setText(value)},[value,dirty])
      const invalid = machineName && !validDisplayNameLength(text)
      return h('form',{className:'dai-stack',onSubmit:async e => {e.preventDefault();if (disabled || invalid) return;const r = await save(machineName ? normalizeDisplayName(text) : text);if (r?.ok) setDirty(false)}},
        h('label',{className:'dai-stack'},h('b',null,title),h('div',{className:'dai-row'},h('input',{className:'dai-input',value:text,disabled,'aria-invalid':invalid || undefined,onChange:e => {setText(e.target.value);setDirty(true)}}),h(Button,{type:'submit',disabled:disabled || invalid},t('Save')))),
        h('div',{className:'dai-muted',role:invalid ? 'status' : undefined},invalid ? t('Display name exceeds 64 UTF-8 bytes.') : help))
    }
    function TeamTab({inbox,state,space}) {
      const t = useText(),team = state.team,[change,setChange] = React.useState(false),[deskPick,setDeskPick] = React.useState(undefined),[manage,setManage] = React.useState(false),[kick,setKick] = React.useState(undefined),[invite,setInvite] = React.useState(undefined),[web,setWeb] = React.useState(undefined)
      if (!team) return h('div',{className:'dai-muted'},t(state.teamError ? 'Team unavailable' : 'Reading the team…'))
      if (!space) return h('div',{className:'dai-stack dai-muted'},t('Not on a relay: only local sessions can message each other.'),t('To join a team, paste an invite to your coding agent.'),
        (team.local || []).map(s => h('div',{key:s.threadId,className:'dai-row'},h('span',{className:'dai-address'},s.name),s.host,s.pending ? ' · '+s.pending : '')))
      const local = team.local || [],role = space.me?.role || 'member',rank = {member:1,admin:2,master:3},disabled = !!state.pending || state.teamLoading || !!state.teamError || !!space.relayError
      const desk = team.desks?.[space.space] || state.snap.desks?.[space.space]
      const deskName = desk ? (desk.source === 'none' ? undefined : desk.name) : team.desk?.name || team.frontDesk
      const call = body => inbox.action({...body,space:space.space},'Saved.')
      // What happens is shown right below the button; making one asks the relay, which can take seconds.
      const copyInvite = async (role,text) => {
        let phase = 'copied'
        try {await navigator.clipboard.writeText(text)} catch {phase = 'shown'}
        setInvite({role,phase,text})
      }
      const makeInvite = async role => {
        setInvite({role,phase:'making'})
        const r = await inbox.action({action:'invite',role,space:space.space})
        if (r?.ok) await copyInvite(role,r.invite.message)
        else setInvite(r?.stale ? undefined : {role,phase:'failed'})
      }
      const inviteMade = invite?.phase === 'copied' || invite?.phase === 'shown'
      const others = (space.machines || []).filter(m => !m.me)
      return h('div',{className:'dai-stack'},
        local.some(s => s.pending) ? h('details',{className:'dai-stack'},h('summary',{className:'dai-link'},t('More waiting for other sessions')),local.filter(s => s.pending).map(s => h('div',{key:s.threadId,className:'dai-row'},h('span',{className:'dai-address'},s.name),s.pending + ' · ' + t('Waiting')))) : null,
        h(Section,{title:t('This machine') + ' · ' + space.device,right:h('span',{className:'dai-badge'},role)},
          h('div',{className:'dai-row'},h('span',{className:'dai-address'},'@' + space.device + ' → ' + (deskName || t('no one'))),h(Button,{disabled,onClick:() => {setChange(!change);setDeskPick(undefined)}},t(change ? 'Done' : 'Change'))),
          change ? h('label',{className:'dai-stack'},t('Front desk'),h('select',{className:'dai-input',value:deskPick ?? deskValue(desk),disabled,onChange:e => setDeskPick(e.target.value)},
            h('option',{value:''},t('No one (messages appear in every session)')),h('option',{value:'default'},t('Use machine default')),local.map(s => h('option',{key:s.threadId,value:s.threadId},s.name + ' · ' + s.host))),
            deskPick !== undefined ? h('div',{className:'dai-card'},t('Replace the current front desk? Its previous session will be notified.'),h('div',{className:'dai-row'},h(Button,{disabled,primary:true,onClick:async () => {const r = await call({action:'front-desk',target:deskPick || 'none'});if (r?.ok) {setDeskPick(undefined);setChange(false)}}},t('Save')),h(Button,{onClick:() => setDeskPick(undefined)},t('Cancel')))) : null) : null,
          h('div',{className:'dai-muted'},t('Shared here') + ': ' + (local.filter(s => (s.reach?.[space.space] ?? s.visibility) === 'shared').map(s => s.name).join(' · ') || t('none')))),
        h(Section,{title:t('Other machines') + ' · ' + others.length,right:rank[role] >= 2 ? h('div',{className:'dai-row'},h(Button,{primary:true,disabled,onClick:() => makeInvite('member')},t('Invite')),h(Button,{onClick:() => setManage(!manage),'aria-expanded':manage},t('Manage') + (manage ? ' ▾' : ' ▸'))) : null},
          invite ? h('div',{className:'dai-card',role:'status'},
            invite.phase === 'making' ? h('div',null,t('Making an invite…')) : invite.phase === 'failed' ? h('div',{className:'dai-warn'},'⚠ '+t('No invite made')) :
              invite.phase === 'copied' ? h('b',null,'✓ '+t(invite.role === 'admin' ? 'Admin invite copied' : 'Invite copied')) :
                h('div',null,t('Copying did not work here; copy the invite by hand:'),h('pre',{className:'dai-pre'},invite.text)),
            inviteMade ? h('div',{className:'dai-muted'},t('Send it privately to the other computer or teammate; they paste it to their coding agent. Works once, for 24 hours.')) : null,
            invite.phase === 'making' ? null : h('div',{className:'dai-row'},inviteMade ? h(Button,{onClick:() => copyInvite(invite.role,invite.text)},t('Copy again')) : null,h(Button,{onClick:() => setInvite(undefined)},t('Done')))) : null,
          space.relayError ? h('div',{className:'dai-warn',role:'alert'},space.relayError) : null,
          !others.length && !space.relayError ? h('div',{className:'dai-muted'},t('No one has joined yet.')) : null,
          others.map(m => h('div',{key:m.name,className:'dai-card'},h('div',{className:'dai-row dai-between'},h('b',null,m.name + (m.displayName ? ' · ' + m.displayName : '')),h('span',{className:'dai-muted'},team.now-(m.lastSeen || 0) < 90 ? '● '+t('online') : '○ '+(m.lastSeen ? new Date(m.lastSeen*1000).toLocaleString() : '—'))),
            m.sessions?.length ? m.sessions.map(s => h('div',{key:s.name,className:'dai-address'},s.name + '@' + m.name + (s.front ? ' · '+t('Front desk') : '') + (s.summary ? ' · '+s.summary : ''))) : h('div',{className:'dai-muted'},t('Nothing shared yet')))),
          manage && rank[role] >= 2 ? h('div',{className:'dai-card'},role === 'master' ? h(Button,{disabled,onClick:() => makeInvite('admin')},t('Invite an admin')) : null,
            h(Button,{disabled,onClick:async () => {const r = await call({action:'web'});if (r?.ok) {try {const u = new URL(r.url);if (!safeRelayUrl(u)) throw new Error('HTTPS or localhost HTTP required');setWeb(u.href)} catch (e) {inbox.report('Action failed',String(e))}}}},t('Open the web page')),
            web ? h('a',{href:web,target:'_blank',rel:'noopener noreferrer',className:'dai-link'},t('Open relay page')) : null,
            (space.invites || []).map(i => h('div',{key:i.id,className:'dai-row'},i.role + ' · ' + new Date(i.expires*1000).toLocaleString(),h(Button,{disabled,onClick:() => call({action:'cancel-invite',id:i.id})},t('Cancel')))),
            others.map(m => h('div',{key:'manage-'+m.name,className:'dai-stack'},h('div',{className:'dai-row'},m.name + ' · ' + m.role,
              role === 'master' && m.role !== 'master' ? h(Button,{disabled,onClick:() => call({action:'role',machine:m.name,role:m.role === 'admin' ? 'member' : 'admin'})},t(m.role === 'admin' ? 'Make member' : 'Make admin')) : null,
              rank[role] > rank[m.role] ? h(Button,{disabled,onClick:() => setKick(m.name)},t('Remove…')) : null),
              kick === m.name ? h('div',{className:'dai-card'},t('Remove this machine? It will need a new invite to return.'),h('div',{className:'dai-row'},h(Button,{disabled,onClick:async () => {const r = await call({action:'kick',machine:m.name});if (r?.ok) setKick(undefined)}},t('Remove')),h(Button,{onClick:() => setKick(undefined)},t('Cancel')))) : null))) : null))
    }
    function SettingsTab({inbox,state}) {
      const t = useText(),snap = state.snap,spaces = state.team?.spaces || [],disabled = !!state.pending || !!state.error
      return h('div',{className:'dai-stack'},
        h(Section,{title:t('This session')},h('div',{className:'dai-card'},
          h(Field,{title:t('Name'),value:snap.session.name,disabled,help:t('2–32 lowercase letters, digits or dashes.'),save:name => inbox.action({action:'rename',name},'Saved.')}),
          h(Field,{title:t('What it works on'),value:snap.session.summary,disabled,help:t('One line shown next to the session. Empty clears it.'),save:text => inbox.action({action:'summary',text},'Saved.')}),
          spaces.length ? h(Section,{title:t('Who can reach it')},spaces.map(s => {const v = snap.session.reach?.[s.space] ?? 'local',on = v === 'shared' || v === 'front';return h('div',{key:s.space,className:'dai-row'},h('b',null,s.space),
            h(Button,{primary:!on,disabled:disabled || state.teamLoading || !!state.teamError,'aria-pressed':!on,onClick:() => on && inbox.action({action:'share',on:false,space:s.space},'Saved.')},t('Local only')),
            h(Button,{primary:on,disabled:disabled || state.teamLoading || !!state.teamError,'aria-pressed':on,onClick:() => !on && inbox.action({action:'share',on:true,space:s.space},'Saved.')},t('Shared')),h('span',{className:'dai-muted'},t(reachLabel(v))))}),h('div',{className:'dai-muted'},t('Each space sees only sessions shared in it. Change the front desk in Team.'))) : null)),
        spaces.length ? h(Section,{title:t('This machine')},spaces.map(s => h(Field,{key:s.space,title:t('Display name')+' · '+s.space,value:s.me?.displayName,disabled:disabled || state.teamLoading || !!s.relayError || !!state.teamError,machineName:true,help:t('Shown next to this machine’s address; empty clears it. Limit: 64 UTF-8 bytes.'),save:name => inbox.action({action:'set-name',name,space:s.space},'Saved.')}))) : null,
        h(Section,{title:t('Problems')+' · '+state.problems.length,right:state.problems.length ? h(Button,{onClick:inbox.clearProblems},t('Clear')) : null},state.problems.length ? state.problems.map((p,i) => h('div',{key:i,className:'dai-card'},h('div',{className:'dai-row'},h('b',null,t(p.title)),h('span',{className:'dai-muted'},new Date(p.at).toLocaleTimeString()+(p.count > 1 ? ' · ×'+p.count : ''))),h('div',{className:'dai-muted'},t(p.detail)))) : h('div',{className:'dai-muted'},t('No problems so far.'))),
        h(Section,{title:t('About')},h('div',{className:'dai-muted'},'Agent Msg Delivery 0.2.7 · DSH',h('div',null,t('Checks messages every 3 seconds; team every 30 seconds while open.'))),spaces.length ? spaces.map(s => h('div',{key:s.space,className:'dai-muted dai-address'},s.space+' · '+s.relay+' · '+s.device+' ('+(s.me?.role || '?')+')')) : h('div',{className:'dai-muted'},t('Not on a relay: only local sessions can message each other.'))))
    }
    function Pane({inbox}) {
      const t = useText(),state = useInbox(inbox),[picked,setPicked] = React.useState(undefined)
      React.useEffect(() => setPicked(undefined),[state.sessionId])
      if (!state.sessionId) return h('div',{className:'dai-pane dai-muted'},h('style',null,CSS),t('Open a session to see its inbox.'))
      if (!state.snap) return h('div',{className:'dai-pane dai-muted',role:state.error ? 'alert' : 'status'},h('style',null,CSS),t(state.error ? 'Inbox unavailable' : 'Loading inbox…'),state.error ? ': '+state.error : '')
      const snap = state.snap,space = selectedSpace(state.team,snap,picked),{waiting} = groups(snap)
      return h('div',{className:'dai-pane'},h('style',null,CSS),
        h('div',{className:'dai-stack'},h('div',{className:'dai-row dai-between'},h('h2',{className:'dai-title'},t('Agent Msg Inbox')),h('span',{className:'dai-badge'},t(reachLabel(space ? snap.session.reach?.[space.space] : snap.session.visibility)))),h('div',{className:'dai-address'},snap.session.name+(space ? '@'+space.device+' · '+space.space : '')),
          h('div',{className:'dai-row dai-tabs',role:'group','aria-label':t('Agent Msg Inbox')},['inbox','team','settings'].map(tab => h(Button,{key:tab,primary:state.tab === tab,'aria-pressed':state.tab === tab,onClick:() => inbox.setTab(tab)},t({inbox:'Inbox',team:'Team',settings:'Settings'}[tab])+(tab === 'inbox' && waiting.length ? ' · '+waiting.length : tab === 'settings' && state.problems.length ? ' ⚠' : ''))))),
        state.error ? h('div',{className:'dai-warn',role:'alert'},t('Inbox unavailable')+': '+state.error,h('div',null,t('Nothing is delivered until the inbox can be read again.'))) : null,
        state.notice ? h('div',{className:state.notice.bad ? 'dai-warn' : 'dai-muted',role:state.notice.bad ? 'alert' : 'status'},(state.notice.bad ? '⚠ ' : '✓ ')+t(state.notice.title),state.notice.detail ? h('div',null,t(state.notice.detail)) : null,h(Button,{onClick:inbox.clearNotice},t('Dismiss'))) : null,
        state.tab !== 'inbox' ? h('div',{className:'dai-row'},h(Button,{disabled:state.teamLoading,onClick:inbox.refreshTeam},t(state.teamLoading ? 'Reading the team…' : 'Refresh')),state.teamError ? h('span',{className:'dai-warn'},t('Team unavailable')+': '+state.teamError) : null) : null,
        state.tab === 'team' && (state.team?.spaces || []).length > 1 ? h('label',{className:'dai-row'},t('Space'),h('select',{className:'dai-input',value:space?.space || '',onChange:e => setPicked(e.target.value)},state.team.spaces.map(s => h('option',{key:s.space,value:s.space},s.space)))) : null,
        state.tab === 'inbox' ? h(InboxTab,{key:state.sessionId,inbox,snap,sid:state.sessionId}) : state.tab === 'team' ? h(TeamTab,{key:state.sessionId+':'+space?.space,inbox,state,space}) : h(SettingsTab,{key:state.sessionId,inbox,state}))
    }
    function Band({inbox,openPane}) {
      const t = useText(),state = useInbox(inbox)
      if (!state.snap) return null
      const waiting = groups(state.snap).waiting.length,auto = state.snap.auto?.state === 'active'
      if (!waiting && !auto) return null
      return h('div',{className:'dai-band'},h('style',null,CSS),h('span',null,'📥 '+t('Agent Msg Inbox')+' · '+state.snap.session.name+' · '+waiting+' '+t('Waiting')+(auto ? ' · '+t('delivery.auto') : '')),h(Button,{onClick:openPane},t('Open inbox')))
    }
    function InboxIcon({size = 22,className}) {
      return h('svg',{width:size,height:size,viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',strokeWidth:1.6,strokeLinecap:'round',strokeLinejoin:'round',className,'aria-hidden':true},h('path',{d:'M4 13l2.4-6.4A1 1 0 0 1 7.3 6h9.4a1 1 0 0 1 .9.6L20 13'}),h('path',{d:'M4 13v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5h-4.5a3.5 3.5 0 0 1-7 0H4z'}))
    }
    function apply(ctx) {
      const inbox = createInbox()
      ctx.effect(() => {inbox.start();return () => inbox.stop()},'agent-inbox: poller')
      let openPane = () => {},binding = createLocaleBinding()
      ctx.inject(['locale'],native => { binding = createLocaleBinding(native) })
      const localized = component => h(Localized,{binding},component)
      ctx.inject(['sidebarRight','sidebarRightTabs'],native => {
        let introduced = false
        // Someone who has just installed this does not know that there is a panel: it opens by itself once.
        const introduce = async () => {
          if (introduced || !native.sidebarRight.mounted.getSnapshot()) return
          introduced = true
          try {if (await inbox.introduce()) openPane()} catch {}
        }
        const follow = () => {inbox.setSession(native.sidebarRight.mounted.getSnapshot());void introduce()}
        native.effect(() => native.sidebarRight.mounted.subscribe(follow),'agent-inbox: follow session')
        openPane = () => {try {native.sidebarRight.openTab('agent-inbox')} catch (e) {inbox.report('Action failed',String(e))}}
        native.effect(() => native.sidebarRightTabs.register({id:TAB_ID,kind:'agent-inbox',title:() => binding.translate('Agent Msg Inbox'),guide:[{id:'open',order:60,title:() => binding.translate('Agent Msg Inbox'),description:() => binding.translate('Messages from other agents for this session'),icon:InboxIcon}]}),'agent-inbox: tab')
        native.slots.inject('sidebar.right.pane.tab',() => native.slots.register({name:'sidebar.right.pane.tab',key:TAB_ID},() => localized(h(Pane,{inbox}))))
        follow()
      })
      ctx.slots.inject('conversation.input.dock',() => ctx.slots.register({name:'conversation.input.dock',id:'agent-inbox-band',order:40},() => localized(h(Band,{inbox,openPane:() => openPane()}))))
    }
    return {apply,createLocaleBinding,inject:['slots'],createInbox,groups,selectedSpace,safeRelayUrl,remote,deskValue,displaySender,validDisplayNameLength}
  },
})
