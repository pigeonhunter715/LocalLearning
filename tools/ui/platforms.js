'use strict'

// Only the current tab holds diagnostic results. Credentials never return from the API.
const connections = (() => {
  const titles = {
    youtube: '公开视频与频道',
    bili: '视频与分集',
    archive: '开放音视频',
    paper: '研究文献与摘要',
    peer: '分布式视频索引',
    daily: '公开视频索引',
  }
  const marks = {
    youtube:
      '<rect x="2" y="5" width="20" height="14" rx="4" fill="currentColor"/><path d="M10 9l6 3-6 3z" fill="white"/>',
    bili: '<path d="m7 3 3 3m7-3-3 3M6 6h12a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V9a3 3 0 0 1 3-3zM8 11v3m8-3v3" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>',
    archive:
      '<path fill="currentColor" d="M2 7l10-5 10 5v1H2zm1 12h18v2H3zm2-9h2v8H5zm6 0h2v8h-2zm6 0h2v8h-2z"/>',
    peer: '<path d="M5 2v20l8-5v-5l5 3 4-3L5 2Z" fill="currentColor"/>',
    daily:
      '<path d="M16 3v6a6.6 6.6 0 1 0 0 10v1h4V2zM12 17a3.5 3.5 0 1 1 0-7 3.5 3.5 0 1 1 0 7Z" fill="currentColor" fill-rule="evenodd"/>',
  }
  const logo = (p) =>
    `<span aria-hidden="true" class="platform-logo logo-${e(p.code)}">${marks[p.code] ? `<svg viewBox="0 0 24 24">${marks[p.code]}</svg>` : icon('paper', 24)}</span>`
  const labels = {
    link: '验证链接',
    account: '验证账号',
    browser: '验证登录',
    media: '检测轨道',
    search: '测试搜索',
  }
  const results = new Map(),
    flows = new Map()
  let current = null,
    timer
  const toggle = (p, k, text, disabled = false) =>
    `<button type="button" role="switch" aria-label="${e(text)}" aria-checked="${p[k]}" data-do="pc:${k}" class="platform-toggle" ${disabled ? 'disabled' : ''}><span></span></button>`
  const tool = (op, name, cls = 'outline', ico = '') => btn('pc:' + op, name, cls, ico)
  const badge = (text, kind = '') => `<span class="pc-badge ${kind}">${e(text)}</span>`
  const testId = (code, k) => code + '-' + k
  const result = (p, k) => {
    const value = results.get(testId(p.code, k))
    if (!value) return ''
    const tracks = value.tracks
    return `<div role="status" class="pc-result ${value.loading ? 'testing' : value.ok ? 'success' : 'issue'}">${icon(value.loading ? 'clock' : value.ok ? 'check' : 'info', 17)}
     <div>${e(value.message)}${tracks ? `<div class="meta">${fmt(value.duration)}　字幕 ${tracks.subtitle}　音频 ${tracks.audio}　视频 ${tracks.video}</div>` : ''}
      ${k === 'media' && value.ok && value.url ? btn('learnlink:' + encodeURIComponent(value.url), '学习这条视频', 'link', 'right') : ''}
     </div><small>${e(value.at)}</small></div>`
  }
  function biliLogin(p) {
    const { account: a, waiting, message, pending_profile } = p.browser
    const status = waiting
      ? badge('等待登录', 'amber')
      : !a
        ? badge('未登录', 'neutral')
        : a.expired
          ? badge('需要重新登录', 'amber')
          : badge('已登录', 'green')
    let actions = tool('web_login', '登录 B 站', 'primary', 'person')
    let detail =
      '可以免登录测试公开搜索。要使用账号，请在新开的首页点「登录」，看到自己的头像后关闭这次打开的 Edge 窗口。'
    if (waiting) {
      detail = e(message)
      actions =
        tool('web_check', '已关闭窗口，检查登录', 'outline', 'check') +
        tool('web_cancel', '停止等待', 'link')
    } else if (pending_profile) {
      actions =
        tool('web_check', '重新验证', 'primary', 'check') +
        tool('web_reopen', '重新打开首页', 'outline') +
        tool('web_forget', '清除登录', 'pc-remove')
      detail = '专用浏览器数据已保留。请先关闭专用窗口，再验证登录。'
    } else if (a) {
      actions =
        tool('browser', labels.browser) +
        tool('web_reopen', a.expired ? '重新打开首页' : '打开首页核对', 'outline') +
        tool('web_forget', a.expired ? '清除登录' : '退出登录', 'pc-remove')
      detail = a.expired
        ? '请从官网首页右上角重新登录，完成后关闭专用窗口。'
        : '当前账号「' +
          e(a.name) +
          '」 · 上次验证 ' +
          new Date(a.checked * 1000).toLocaleString('zh-CN', { hour12: false })
    }
    return `<div class="pc-block pc-bili-login"><div class="pc-line"><div class="pc-info"><h3>哔哩哔哩账号 ${status}</h3><p id="pc-bili-state" role="status">${detail}</p></div>
      <div class="buttons">${actions}</div></div>
      <small>国内站 www.bilibili.com · 登录后，测试搜索和已开启的自动搜索会使用此账号。指定链接仍仅检查公开媒体。</small>
      ${waiting || !a || a.expired ? '<small>如果带 Google 或 Facebook 选项的登录框提示版本不支持，请关掉登录框，回首页再点右上角「登录」。</small>' : ''}
      ${!waiting && message ? `<p class="pc-hint" role="status">${e(message)}</p>` : ''}
      <div id="pc-browser">${result(p, 'browser')}</div></div>`
  }
  function account(p) {
    const a = p.account
    const status = !a
      ? '未连接'
      : a.expired && !a.renewable
        ? '需要重新授权'
        : a.expired
          ? '待续期'
          : a.soon
            ? '即将到期'
            : '已授权'
    let buttons = tool('login', a ? '重新授权' : '连接账号', 'outline', 'person')
    if (p.flow.waiting) {
      buttons =
        (flows.has(p.code) ? link(flows.get(p.code), '前往授权') : '') +
        (p.flow.manual ? tool('finish', '完成授权') : '') +
        tool('cancel', '取消授权流程', 'link')
    } else if (a) {
      buttons =
        tool('account', labels.account) +
        (a.renewable ? tool('refresh', '续期', 'link') : '') +
        buttons +
        tool('forget', '断开', 'pc-remove')
    }
    const detail = a
      ? !a.expires
        ? `${e(a.label)} · 平台已拒绝当前授权，请重新连接。`
        : `${e(a.label)} · 访问令牌有效至 ${new Date(a.expires * 1000).toLocaleString('zh-CN', { hour12: false })}`
      : p.code === 'youtube'
        ? '可选。读取频道信息，缺少 API 密钥时用于搜索。'
        : '仅用于验证开发者应用的账号信息。普通账号请使用上方的「登录 B 站」。'
    return `<div class="pc-block"><div class="pc-line"><div class="pc-info"><h3>账号授权 ${badge(status, !a ? 'neutral' : a.expired || a.soon ? 'amber' : 'green')}</h3><p>${detail}</p></div><div class="buttons">${buttons}</div></div>
     ${p.flow.waiting ? '<p class="pc-hint">请在平台官网完成授权。10 分钟内有效，完成后此处会自动更新。</p>' : p.flow.message && p.flow.message !== '账号已连接' ? `<p class="pc-hint">${e(p.flow.message)}</p>` : ''}
     <div id="pc-account">${result(p, 'account')}</div></div>`
  }
  function settings(p) {
    if (!p.searchable)
      return '<div class="pc-block pc-info"><h3>手动收集候选</h3><p>在联网学习报告中选择「补充视频链接」。此来源尚未配置自动搜索接口。</p></div>'
    const youtube = p.code === 'youtube'
    const local = p.key === 'local'
    const prompt = youtube
      ? p.key
        ? '搜索使用已配置的 API 密钥。'
        : p.configured
          ? '搜索使用已授权的 YouTube 账号。'
          : '保存 API 密钥或连接账号后可用。'
      : p.code === 'bili'
        ? '开启后，联网学习会发送一个公开主题词，最多返回 8 条线索。'
        : p.spec
          ? '每次联网学习最多发送一个公开主题词至 ' + e(new URL(p.spec.api).hostname)
          : '联网学习时，向此平台发送公开主题词。'
    const keyState = local ? '本机已保存' : p.key ? '来自环境变量' : '未配置'
    return `${p.browser ? biliLogin(p) : ''}<div class="pc-block pc-line"><div class="pc-info"><h3>自动搜索 ${!p.configured ? badge('待配置', 'amber') : badge(p.ready ? '已开启' : '已关闭', p.ready ? 'green' : 'neutral')}</h3><p>${prompt}</p></div>
    ${toggle(p, 'automatic', '自动搜索', !p.searchable || !p.configured)}</div>
    ${youtube ? `<div class="pc-block pc-line"><div class="pc-info"><h3>API 密钥 ${badge(keyState, p.key ? 'green' : 'neutral')}</h3><p>用于 YouTube Data API v3，保存在当前 Windows 用户下。</p></div><div class="buttons">${tool('key', local ? '更换密钥' : '配置密钥', local ? 'outline' : 'primary', 'key')}${local ? tool('clear_key', '移除', 'pc-remove') : ''}</div></div>` : ''}
    ${p.browser ? `<details class="pc-advanced" ${p.flow.waiting || p.account ? 'open' : ''}><summary>高级选项 · 开放平台授权</summary>${account(p)}</details>` : p.login ? account(p) : ''}`
  }
  function tests(p, tools) {
    if (!p.searchable && !p.direct && !p.spec) return ''
    const sample = p.code === 'bili' ? '延时摄影' : 'timelapse'
    const missing = Object.keys(tools).filter((k) => !tools[k])
    return `<section class="panel pc-tests"><div class="between"><h2>连接测试</h2>${p.direct ? badge(missing.length ? '缺少 ' + missing.join('、') : '本机工具就绪', missing.length ? 'amber' : 'green') : ''}</div>
    ${p.spec ? `<div class="pc-block"><div class="pc-info"><h3>候选链接</h3><p>仅在本机验证链接规则，不访问网站。</p></div><div class="pc-url"><input id="pc-link-url" aria-label="待验证的候选链接" type="url" maxlength="2000" placeholder="${e(p.spec.link.replace('{id}', '123456'))}">${tool('link', labels.link, 'outline', 'check')}</div><div id="pc-link">${result(p, 'link')}</div></div>` : ''}
    ${p.searchable ? `<div class="pc-block"><div class="pc-line"><div class="pc-info"><h3>搜索接口</h3><p>用「${sample}」试搜一次${p.code === 'youtube' ? '，会使用项目配额' : ''}。不会创建任务。</p></div>${tool('search', labels.search, 'outline', 'search')}</div><div id="pc-search">${result(p, 'search')}</div></div>` : ''}
    ${
      p.direct
        ? `<div class="pc-block"><div class="pc-info"><h3>指定链接</h3><p>只检查公开的字幕、音频和视频轨道。${p.login ? '账号授权不会用于获取媒体。' : ''}</p></div>
    <div class="pc-url"><input id="pc-url" aria-label="待检测的视频链接" type="url" autocomplete="off" maxlength="2000" placeholder="${p.code === 'bili' ? 'https://www.bilibili.com/video/BV…' : p.code === 'youtube' ? 'https://www.youtube.com/watch?v=…' : 'https://archive.org/details/…'}">${tool('media', labels.media, 'outline', 'play')}</div>
    <div id="pc-media">${result(p, 'media')}</div></div>`
        : ''
    }</section>`
  }
  function screen(data, code) {
    const list = data.items
    const p = list.find((v) => v.code === code) || list[0]
    current = p
    const inactive = !p.allowed
      ? '本机配置已禁用该平台，请检查 runtime.local.toml。'
      : '此平台已停用。启用后可以配置和测试连接。'
    const total = list.filter((x) => x.enabled).length
    const status = p.enabled
      ? p.ready
        ? '已开启搜索'
        : p.configured
          ? '仅手动使用'
          : '搜索待配置'
      : '已停用'
    return `<div class="pc-shell">
    <div class="pc-intro"><span>管理联网学习使用的来源。设置在这台电脑的两个资料库中通用。</span>${btn('sc:add', '添加平台', 'primary', 'plus')}</div>
    <div class="pc-layout"><div class="panel pc-list"><div class="between"><h2>内容来源</h2><small>启用 ${total} / ${list.length}</small></div>
    <div class="pc-choices">${list.map((x) => `<button type="button" data-do="connections:${e(x.code)}" aria-current="${p.code === x.code}" class="pc-choice">${logo(x)}<span><b>${e(x.name)}</b><small>${e(!x.enabled ? '已停用' : state.platform_warnings?.includes(x.code) ? '请检查账号授权' : titles[x.code] || (x.spec ? '自定义来源' : '扩展插件'))}</small></span><i class="pc-light ${!x.enabled ? '' : x.ready ? 'ready' : x.configured ? 'manual' : 'setup'}" title="${!x.enabled ? '已停用' : x.ready ? '自动搜索' : x.configured ? '手动使用' : '等待配置'}"></i></button>`).join('')}</div>
    <div class="pc-note">${icon('lock', 16)}<span>凭据由 Windows 加密保存，不进入知识库或备份。</span></div></div>
    <div class="pc-main"><section class="panel pc-config">
      <div class="pc-head">${logo(p)}<div><h2>${e(p.name)}</h2><small>${status}${p.direct ? '　·　指定链接' : ''} ${p.shortcut && p.enabled ? '　' + link(p.shortcut, '网页搜索') : ''}</small></div>
      <div class="pc-state">${p.enabled ? '已启用' : '已停用'}${toggle(p, 'enabled', '启用平台', !p.allowed)}</div></div>
      <div class="pc-caps">${[
        p.searchable && '自动搜索',
        p.shortcut && '网页搜索',
        p.links && '链接识别',
        p.browser ? '官网登录' : p.login && '账号授权',
        p.abstracts && '开放摘要',
        p.media && '开放媒体',
        p.direct && '字幕',
        p.direct && '音频',
        p.direct && '视频',
      ]
        .filter(Boolean)
        .map((t) => badge(t, 'neutral'))
        .join('')}</div>
      ${p.spec ? `<div class="pc-block pc-info"><h3>自定义平台</h3><p>${e(p.spec.link)}</p><div class="buttons">${btn('sc:edit:' + p.code, '编辑模板', 'link')}${tool('export', '导出 JSON', 'link')}${tool('remove', '移除平台', 'pc-remove')}</div></div>` : ''}
      ${p.enabled ? settings(p) : `<div class="pc-block pc-info"><p>${inactive}</p><div class="buttons">${p.key === 'local' ? tool('clear_key', '移除本机密钥', 'pc-remove') : ''}${p.account ? tool('forget', '断开账号', 'pc-remove') : ''}${p.browser?.account || p.browser?.pending_profile ? tool('web_forget', '清除登录', 'pc-remove') : ''}</div></div>`}</section>
      ${p.enabled ? tests(p, data.tools) : ''}</div></div></div>`
  }
  async function loadPanel(code, id) {
    const data = await api('platforms')
    if (id !== gen) return ''
    const changed = data.items.find((x) => x.code === code)
    if (changed?.spec && current?.code === code && current.revision !== changed.revision)
      for (const k of Object.keys(labels)) results.delete(testId(code, k))
    const html = screen(data, code)
    clearTimeout(timer)
    if (current.flow?.waiting || current.browser?.waiting) {
      timer = setTimeout(async function check() {
        if (route !== 'connections' || id !== gen) return
        try {
          const res = await api('platforms')
          if (route !== 'connections' || id !== gen) return
          const item = res.items.find((x) => x.code === current.code)
          if (current.browser?.waiting && !item.browser.waiting) {
            toast(
              item.browser.message || (item.browser.account ? '已确认 B 站账号' : '登录状态已更新'),
            )
            return render()
          }
          if (item.browser?.waiting && $('#pc-bili-state'))
            $('#pc-bili-state').textContent = item.browser.message
          if (item.flow.waiting || (item.browser?.waiting && !current.flow.waiting)) {
            timer = setTimeout(check, 2000)
            return
          }
          flows.delete(current.code)
          if (modal.open && $('#box .auth-next')) modal.close()
          toast(item.flow.message || '授权状态已更新')
          await render()
        } catch (err) {
          toast(err.message)
        }
      }, 2000)
    }
    return html
  }
  async function operate(p, op, fields = {}) {
    const result = await api('platforms', { op, code: p.code, revision: p.revision, ...fields })
    if (op !== 'begin') flows.delete(p.code)
    for (const kind of Object.keys(labels)) results.delete(testId(p.code, kind))
    if (route === 'connections' && current.code === p.code) {
      if (op === 'begin') flows.set(p.code, result.url)
      await render()
      if (op === 'begin') {
        show(
          '在官方页面确认授权',
          `<div class="auth-next"><p>请核对应用名称和授权范围。只在平台官网登录，完成后回到此页。</p>
        <p>${link(result.url, '前往 ' + p.name + ' 授权')}</p>${result.manual ? '<p>授权完成后，在平台管理中点「完成授权」，粘贴你所管理的回调页完整地址。</p>' : ''}</div>`,
          '返回平台管理',
          () => {},
        )
      } else toast(result.message)
    }
  }
  function login(p) {
    const google = p.code === 'youtube'
    const site = google
      ? 'https://console.cloud.google.com/apis/credentials'
      : 'https://open.bilibili.com/'
    show(
      '连接 ' + p.name + ' 账号',
      `<p>${google ? '使用已启用 YouTube Data API v3 的 Google 桌面应用。申请 YouTube 只读权限，用于频道确认和可选的搜索。' : '使用你在哔哩哔哩开放平台登记的网页应用，需具备 USER_INFO 权限。只用于读取授权账号的基本信息。'}</p>
      ${link(site, '管理开发者应用')}
      ${google ? '<label>导入桌面客户端 JSON（可选）<input type="file" id="pc-file" accept=".json,application/json"></label>' : ''}
      <label>Client ID<input type="text" required name="client" autocomplete="off" maxlength="220"></label>
      <label>Client Secret<input type="password" required name="secret" autocomplete="new-password" maxlength="512"></label>
      ${google ? '' : `<label>已登记的回调地址<input name="callback" type="url" value="${e(p.callback)}"></label><small>平台不接受本机地址时，只填自己控制的已登记 HTTPS 地址。请勿填写他人提供的中转地址。</small>`}
      <p class="sub">请勿填写账号密码或浏览器 Cookie。凭据保存在当前 Windows 用户下。</p>`,
      '下一步',
      (f) =>
        operate(p, 'begin', {
          client: f.get('client').trim(),
          secret: f.get('secret').trim(),
          callback: f.get('callback') || '',
        }),
    )
    const file = $('#pc-file')
    if (file)
      file.onchange = async () => {
        try {
          const f = file.files[0]
          if (!f || f.size > 30000) throw Error()
          const data = JSON.parse(await f.text()).installed
          if (!data?.client_id || !data.client_secret) throw Error()
          if (!file.isConnected || !modal.open) return
          $('#box [name=client]').value = data.client_id
          $('#box [name=secret]').value = data.client_secret
        } catch {
          toast('请选择 Google 桌面应用的客户端 JSON 文件。')
        } finally {
          file.value = ''
        }
      }
  }
  async function test(p, kind) {
    const input = kind === 'link' ? $('#pc-link-url') : kind === 'media' ? $('#pc-url') : null,
      url = input?.value.trim() || ''
    if (input && !url) {
      input.focus()
      return toast('请先粘贴要检测的视频链接。')
    }
    const id = testId(p.code, kind),
      target = $('#pc-' + kind)
    if (results.get(id)?.loading) return
    const button = $('[data-do="pc:' + kind + '"]')
    const request = { loading: true, message: '正在连接 ' + p.name + '…' }
    results.set(id, request)
    button.disabled = true
    target.innerHTML = result(p, kind)
    let value
    try {
      value = await api('platforms', { op: 'test', code: p.code, revision: p.revision, kind, url })
    } catch (err) {
      value = { ok: false, message: err.message }
    }
    if (results.get(id) !== request) return
    value.at = new Date().toLocaleTimeString('zh-CN', { hour12: false })
    results.set(id, value)
    if (route === 'connections' && current.code === p.code) {
      if (
        value.recheck ||
        kind === 'account' ||
        kind === 'browser' ||
        (p.browser && kind === 'search')
      )
        return render()
      const btn = $('[data-do="pc:' + kind + '"]')
      if (btn) btn.disabled = false
      const box = $('#pc-' + kind)
      if (box) box.innerHTML = result(p, kind)
    }
  }
  document.addEventListener('input', (ev) => {
    if (ev.target.id === 'pc-link-url' && current) {
      results.delete(testId(current.code, 'link'))
      $('#pc-link').replaceChildren()
      $('[data-do="pc:link"]').disabled = false
      return
    }
    if (ev.target.id !== 'pc-url' || !current) return
    results.delete(testId(current.code, 'media'))
    $('#pc-media').replaceChildren()
    $('[data-do="pc:media"]').disabled = false
  })
  async function action(op) {
    const p = current
    if (op === 'export') {
      const a = document.createElement('a')
      a.download = p.name + '.json'
      a.href = URL.createObjectURL(
        new Blob([JSON.stringify(p.spec, null, 2)], { type: 'application/json' }),
      )
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 30000)
      return
    }
    if (op === 'remove')
      return show(
        '移除 ' + p.name + '？',
        '<p>将移除本机的链接模板和搜索配置。已有任务、候选和知识卡保留。</p>',
        '移除平台',
        async () => {
          await api('platforms', { op: 'remove_custom', code: p.code, revision: p.revision })
          await go('connections')
          toast('已移除自定义平台')
        },
      )
    if (op in labels) return test(p, op)
    if (op === 'web_forget')
      return show(
        '退出知映中的 B 站登录？',
        '<p>会清除知映的 B 站专用浏览器数据，包括登录状态和缓存。日常浏览器、开发者授权和学习资料均保留。已开启的自动搜索将恢复为公开搜索。</p>',
        '退出登录',
        () => operate(p, op),
      )
    if (op === 'login') return login(p)
    if (op === 'key')
      return show(
        '配置 YouTube API 密钥',
        `<p>在 Google Cloud 中启用 YouTube Data API v3，再创建只限该 API 使用的密钥。</p>
     <div class="buttons">${link('https://console.cloud.google.com/apis/library/youtube.googleapis.com', '启用 API')} ${link('https://console.cloud.google.com/apis/credentials', '创建密钥')}</div>
     <label>API 密钥<input type="password" name="key" required autocomplete="new-password" placeholder="粘贴密钥" minlength="20" maxlength="160"></label>
     <small>优先使用本机保存的密钥。移除后可继续使用已有的环境变量或授权账号。保存后点「测试搜索」验证。</small>`,
        '加密保存',
        (f) => operate(p, op, { key: f.get('key') }),
      )
    if (op === 'clear_key' || op === 'forget')
      return show(
        op === 'clear_key' ? '移除本机密钥？' : '断开此账号？',
        `<p>${op === 'clear_key' ? '只删除工作台保存的密钥，不会删除 Google 项目密钥或环境变量。' : '清除本机保存的账号和令牌。如需在平台撤销授权，请前往 ' + link(p.code === 'bili' ? 'https://open.bilibili.com/' : 'https://myaccount.google.com/connections', '官方授权管理') + '。'}</p>`,
        '确认',
        () => operate(p, op),
      )
    if (op === 'finish')
      return show(
        '完成哔哩哔哩授权',
        '<label>授权成功后的完整回调地址<input name="url" type="password" autocomplete="off" maxlength="6000" required></label><small>包含一次性授权码，仅用于本次验证。</small>',
        '验证并连接',
        (f) => operate(p, op, { url: f.get('url') }),
      )
    if (op === 'enabled' || op === 'automatic') return operate(p, op, { value: !p[op] })
    return operate(p, op)
  }
  return { loadPanel, action }
})()
