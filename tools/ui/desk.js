'use strict'
const $ = (s) => document.querySelector(s),
  view = $('#view'),
  modal = $('#modal')
const e = (v) =>
  String(v ?? '').replace(
    /[&<>"']/g,
    (s) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[s],
  )
const paths = {
  connections:
    'M3 6h8m5 0h5M3 12h3m5 0h10M3 18h10m5 0h3M11 6a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0M6 12a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0M13 18a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0',
  controls: 'M4 5h16v6H4zM4 14h16v5H4zM8 8h1M8 16.5h1',
  person: 'M8 7a4 4 0 1 0 8 0 4 4 0 1 0-8 0M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2',
  key: 'M14 13a5 5 0 1 0-3-3l-8 8v3h4v-3h3v-2zM17 7h.01',
  clock: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 7v5l3 2',
  check: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M8 12l3 3 5-6',
  home: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  jobs: 'M9 6h12M9 12h12M9 18h12M3 5l1 1 2-2M3 11l1 1 2-2M3 17l1 1 2-2',
  library: 'M4 4h4v16H4z M11 4v16 M14 5l4-1 3 15-4 1z',
  cards: 'M3 10h18v11H3zM5 6h14M8 2h8M7 15h6',
  lock: 'M5 10h14v11H5z M8 10V7a4 4 0 1 1 8 0v3M12 14v3',
  send: 'M4 12h16 M13 5l7 7-7 7',
  upload: 'M12 3v12M6 9l6-6 6 6M4 15v4q0 2 2 2h12q2 0 2-2v-4',
  cloud: 'M8 18H6a4 4 0 1 1 0-8 6 6 0 0 1 12-1 4.5 4.5 0 0 1 0 9H8z',
  paper: 'M5 2h10l4 4v16H5zM14 2v5h5M9 12h6M9 16h4',
  back: 'M20 12H4M11 5l-7 7 7 7',
  play: 'M5 3l15 9-15 9z',
  right: 'M10 5l7 7-7 7',
  search: 'M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0M16 16l6 6',
  world: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M2 12h20M12 2q-8 10 0 20 8-10 0-20',
  info: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 11v6M12 7v.5',
}
const icon = (k, n = 18) =>
  `<svg width="${n}" height="${n}" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round" fill="none" aria-hidden="true"><path d="${paths[k]}"/></svg>`
const btn = (act, txt, cl = '', k = '') =>
  `<button type="button" data-do="${e(act)}" class="${cl}">${k ? icon(k, 16) : ''}${e(txt)}</button>`
const link = (url, txt) =>
  `<a href="${e(url)}" target="_blank" rel="noopener noreferrer">${e(txt)} ↗</a>`
const chip = (s) =>
  `<span class="chip ${/冲突|失败|待核|缺少|中断|重试|已变|待处理/.test(s) ? 'warn' : /取消|中|草稿$|仅线索/.test(s) ? 'grey' : ''}">${e(s)}</span>`
const fmt = (ms) =>
  [Math.floor(ms / 60000), Math.floor(ms / 1000) % 60].map((v) => String(v).padStart(2, '0')).join(':')
const empty = (k, title, detail, html = '') =>
  `<div class="empty">${icon(k, 30)}<b>${e(title)}</b><p>${e(detail)}</p>${html}</div>`
const nav = {
  home: '学习工作台',
  jobs: '任务中心',
  library: '资料库',
  cards: '知识卡',
  connections: '平台管理',
}
const names = {
  frames: '画面',
  passage: '文本',
  speech: '转写',
  ocr: '文字识别',
  subtitle: '字幕',
  measurement: '测量',
}
const statuses = { reviewed: '已复核', contested: '待核对', draft: '草稿' }
const [token, which, firstPage] = location.hash.slice(1).split('/')
if (token) {
  sessionStorage.setItem('desk', token)
  history.replaceState(null, '', location.pathname)
}
const key = sessionStorage.getItem('desk')
let scope = which || sessionStorage.getItem('scope') || 'mine'
let state,
  route = firstPage === 'connections' ? 'connections' : 'home',
  param = '',
  segment = '',
  mode = 'notes',
  draft = '',
  toastId = 0,
  action,
  cardList = [],
  sourceData,
  filter = '',
  q = '',
  gen = 0
function toast(msg) {
  clearTimeout(toastId)
  $('#toast').textContent = msg
  $('#toast').hidden = false
  toastId = setTimeout(() => ($('#toast').hidden = true), 4200)
}
async function api(path, body) {
  const resp = await fetch('/api/' + path + (path.includes('?') ? '&' : '?') + 'scope=' + scope, {
    headers: { 'X-Desk': key || '', 'Content-Type': 'application/json' },
    ...(body ? { method: 'POST', body: JSON.stringify(body) } : {}),
  })
  if (resp.status === 403) throw Error('会话已失效，请双击工作台启动器重新打开。')
  if (!resp.ok) {
    const data = await resp.json().catch(() => ({}))
    throw Error(data.error || '处理失败，请刷新后重试。')
  }
  return resp.json()
}
async function run(op, fields = {}, to) {
  const before = scope,
    res = await api('act', { op, ...fields })
  if (before !== scope) return
  toast(res.message)
  if (to) await go(to)
  else await render()
}
function show(title, body, ok, callback) {
  $('#box').innerHTML = '<h2>' + e(title) + '</h2>' + body
  $('#ok').textContent = ok
  action = callback
  modal.showModal()
}
modal.addEventListener('close', () => {
  if (!modal.open) {
    $('#box').replaceChildren()
    action = null
  }
})
$('#form').onsubmit = async (ev) => {
  ev.preventDefault()
  const f = new FormData(ev.target)
  modal.close()
  try {
    await action(f)
  } catch (err) {
    toast(err.message)
  }
}
function bar() {
  document.body.dataset.page = route
  let active = route === 'source' ? 'library' : route === 'task' ? 'jobs' : route
  $('#nav').innerHTML = Object.keys(nav)
    .map((k) => btn(k, k === 'home' ? '工作台' : nav[k], active === k ? 'active' : '', k))
    .join('')
  const warning = state.platform_warnings || []
  if (warning.length) {
    const item = $('#nav [data-do="connections"]')
    item.classList.add('pc-alert')
    item.title = '平台账号即将到期或需要重新授权'
  }
  $('#title').textContent = route === 'task' ? '学习报告' : route === 'source' ? '资料详情' : nav[route]
  $('#scope').innerHTML = ['mine', 'demo']
    .map((k) => btn('scope:' + k, k === 'mine' ? '个人库' : '演示库', scope === k ? 'on' : ''))
    .join('')
  $('#pick').innerHTML = icon('upload', 16) + '导入资料'
  $('#privacy').innerHTML =
    `<b><i class="dot"></i>本地服务已连接</b><small>${scope === 'mine' ? '已授权 Codex ' + state.shared + ' 张卡' : '演示库与个人库隔离'}</small>${btn('platforms', '运行设置', 'link', 'controls')}<br>${btn('about', '使用与隐私', 'link', 'info')} ${btn('stop', '退出', 'link')}`
}
function cover(s, wide = true) {
  return s && !s.released && ['视频', '图片'].includes(s.kind)
    ? `<img class="thumb" alt="" loading="lazy" src="/media/${scope}/${s.id}/thumb">`
    : `<span class="glyph ${wide ? 'wide ' : ''}${s?.kind === '摘要' ? 'blue' : ''}">${icon(s?.kind === '摘要' ? 'world' : s?.kind === '音频' ? 'play' : 'paper', wide ? 24 : 20)}</span>`
}
function taskRow(t) {
  const s = state.docs.find((x) => t.sources.includes(x.id) && x.kind === '视频')
  return `<button class="line" data-do="task:${t.id}">${cover(s)}<span class="copy"><strong>${e(t.goal)}</strong><small>${t.mode === 'web' ? '联网学习' : '本地归纳'}　·　${t.count} 张卡　·　${e(t.date.slice(5, 16))}</small></span>${chip(t.state)}</button>`
}
function docRow(s, grid = false) {
  return `<button class="${grid ? 'panel' : 'line'}" data-do="source:${s.id}">${cover(s, false)}<span class="copy"><strong>${e(s.title)}</strong><small>${s.kind}　·　${s.total} 段证据 ${s.deep ? ' · 已深读' : ''}</small></span></button>`
}
function displayDocs() {
  const docs = [...state.docs].sort((x, y) => Number(y.kind === '视频') - Number(x.kind === '视频'))
  return (
    docs
      .slice(0, 3)
      .map((s) => docRow(s))
      .join('') ||
    empty(
      'library',
      '还没有资料',
      '可导入视频、文档、音频和图片。',
      btn('pick', '选择本地文件', 'outline'),
    )
  )
}
function composer() {
  const online = mode !== 'notes'
  return `<section class="hero"><h2>今天想学什么？</h2><p>${online ? '从公开资料中筛选证据，回到本机整理笔记。' : '从本地资料中提炼知识，每条笔记都能追溯到原文或画面。'}</p>
 <div class="compose"><textarea id="goal" aria-label="学习目标" maxlength="180" rows="2" placeholder="例如，延时摄影中如何用固定参照物表现云层的变化？">${e(draft)}</textarea>
 <div class="between"><div class="buttons"><div class="seg">${btn('mode:notes', '本地归纳', !online ? 'on' : '', 'library')}${btn('mode:web', '联网学习', online ? 'on' : '', 'world')}</div>
 ${btn('learnlink', '指定链接', 'link', 'world')}${online ? '' : btn('select', filter ? '已选 ' + filter.split(',').length + ' 份' : '指定来源', 'link')}</div><button data-do="start" class="primary">开始学习 ${icon('send')}</button></div></div>
 ${
   online
     ? `<div class="notice"><label class="video-limit">视频获取 <select id="clip" aria-label="视频获取"><option value="web">只检索和读摘要</option><option value="smart">自动选轨学习一个开放条目</option><option value="video">分析一个开放视频</option><option value="long-video">只选长视频（超过 ${state.limits.chapter / 60} 分钟）</option></select></label> <small>最多 ${state.clipMB} MB · ${state.limits.duration / 60} 分钟，长视频逐章归纳</small> <label><input type="checkbox" id="refresh"> 重新检索</label></div><div class="notice">请只填公开主题。检索词会发往 ${e(
         state.platforms
           .filter((x) => x.search)
           .map((x) => x.name)
           .join('、') || '当前没有启用的搜索服务',
       )}。${btn('connections', '管理平台', 'link')}</div>`
     : ''
 }</section>`
}
function home() {
  const st = state,
    n = st.jobs.filter((j) => ['运行中', '等待中'].includes(j.state)).length
  const recent =
    st.history.slice(0, 4).map(taskRow).join('') ||
    empty(
      'jobs',
      '从第一项学习任务开始',
      '先导入本地资料，或选择联网学习。演示库提供真实短片、证据和冲突复核示例。',
      scope === 'mine' ? btn('scope:demo', '查看演示库', 'outline', 'play') : '',
    )
  return (
    composer() +
    `<div id="active">${n ? `<div class="notice">当前有 ${n} 项任务正在处理或排队 ${btn('jobs', '查看任务', 'link', 'right')}</div>` : ''}</div>
 <div class="split"><section class="panel"><div class="between"><h2>最近学习</h2>${btn('jobs', '全部任务', 'link', 'right')}</div>${recent}</section>
 <div class="stack"><section class="panel"><h2>知识库概览</h2><div class="stats">${[
   ['library', st.docs.length, '份资料'],
   ['cards', st.cards, '张知识卡'],
   ['jobs', st.history.length, '个学习任务'],
 ]
   .map(
     ([target, num, txt]) => `<button data-do="${target}"><b>${num}</b><small>${txt}</small></button>`,
   )
   .join('')}</div>
 ${st.contested ? `<div class="notice warn">${st.contested} 张卡片需核对 ${btn('conflicts', '去核对', 'link')}</div>` : ''}</section>
 <section class="panel compact"><div class="between"><h2>资料速览</h2>${btn('library', '查看全部', 'link')}</div>${displayDocs()}</section></div></div>`
  )
}
let historySize = 30
function jobs() {
  const alert = !state.worker.alive || state.worker.delayed || state.worker.status.includes('重试')
  const status = e(state.worker.status)
  return `<div class="flow"><section class="panel"><div class="between"><h2>处理队列</h2><small class="${alert ? 'chip warn' : ''}">工作线程 · ${status}</small></div>${state.jobs.map((j) => `<div class="line"><div class="copy"><strong>${e(j.label)}</strong><small>${e(j.detail || j.created)}</small></div>${chip(j.state)}<div class="buttons">${j.state === '等待中' ? btn('cancel:' + j.id, '取消', 'link') : ['失败', '中断', '已取消', '待处理'].includes(j.state) ? btn('resume:' + j.id, '重试', 'link') : j.task ? btn('task:' + j.task, '查看', 'link') : j.source ? btn('source:' + j.source, '查看', 'link') : ''}</div></div>`).join('') || '<p class="sub">暂无排队任务。</p>'}</section>
 <section class="panel"><div class="between"><h2>学习历史</h2>${btn('home', '新建学习', 'outline')}</div>${state.history.slice(0, historySize).map(taskRow).join('') || empty('jobs', '还没有学习任务', '可在工作台按主题发起学习。')}${state.history.length > historySize ? btn('more', '加载更多', 'link') : ''}</section></div>`
}
function ref(r) {
  return `<div class="ev"><div class="meta">${chip(names[r.kind])} 证据 ${r.id} · ${e(r.locator)}</div><p>${e(r.body)}</p>${btn('source:' + r.source_id + ':' + r.id, r.title || '回看来源 ' + r.source_id, 'link', 'right')}</div>`
}
function back() {
  return btn('back', '返回', 'link', 'back')
}
function notebook(d) {
  const note = (n) =>
    `<p>${e(n.text)}</p><div class="meta">${n.ids.map((i) => btn('cite:' + i, '证据 ' + i, 'link')).join('')} <small>${n.source_count || 1} 个来源组</small></div><hr>`
  if (!d.chapters) return d.notes.map(note).join('')
  const parts = d.chapters
    .map(
      (c, i) =>
        `<details class="chapter" ${i === 0 ? 'open' : ''}><summary>${e(c.label)}<small>${c.size ? c.count + ' 段证据 · ' + c.size + ' 条笔记' : '缺少证据，未覆盖'}</small></summary>${d.notes
          .slice(c.offset, c.offset + c.size)
          .map(note)
          .join('')}</details>`,
    )
    .join('')
  return `<div class="notice ${d.missing ? 'warn' : ''}">${e(d.review)}${d.reused ? ' · 已恢复 ' + d.reused + ' 章' : ''}</div><h3>全片提要</h3>${d.overview.map(note).join('')}<h3>分章笔记</h3>${parts}`
}
const volume = (n) =>
  n >= 1073741824
    ? (n / 1073741824).toFixed(2) + ' GiB'
    : n >= 1e6
      ? (n / 1e6).toFixed(2) + ' MB'
      : Math.ceil(n / 1000) + ' KB'
function estimate(t) {
  const x = t.assessment
  if (!x) return ''
  return `<div class="estimate"><strong>${e(x.title)}</strong><small>${fmt(x.duration)} · 标题与目标词重合度 ${x.overlap}% · 可选轨道 ${e(x.tracks.join('、') || '无')}</small>
 <small>${e(x.advice || '')}${x.known ? btn('source:' + x.known, '查看已有材料', 'link') : ''}</small>
 <p>${e(x.reason)}${x.choice ? ' · ' + (t.state === '预判完成' ? '建议' : '选择') + e(x.choice) : ''}${x.automatic ? '（自动字幕）' : ''}</p>
 <small>${x.size ? '预计 ' + volume(x.size) : '平台未提供准确大小'} · 本次获取 ${volume(t.downloaded)}${x.parallel ? ' · 已在下载时分段转写' : ''}</small>
 ${t.target ? btn('learnlink:' + encodeURIComponent(t.target.url) + ':' + t.id, '选择方式学习', 'link') : ''}</div>`
}
function task(t) {
  const d = t.summary
  return `<div class="flow"><div class="between">${back()}${btn('retry:' + t.id, '重新处理', 'outline')}</div>
 <section class="panel"><h2>${e(t.goal)}</h2><div class="meta">${chip(t.state)}<small>任务 ${t.id}　·　${e(t.started)}　·　${t.refs.length} 段证据</small></div>
 ${estimate(t)}${t.queries.length ? `<p class="sub">检索词　${e(t.queries.join(' / '))}</p>` : ''}${t.errors.map((x) => `<div class="notice warn">${e(x)}</div>`).join('')}</section>
 <section class="details"><div class="panel"><div class="between"><h2>学习笔记</h2>${btn('taskcards:' + t.id, '复核知识卡', 'link')}</div>
 ${
   d
     ? notebook(d) +
       (d.checks || [])
         .map(
           (x) =>
             `<h3>来源对照 · ${e(x.relation)}</h3>${x.quotes.map((v, i) => `<div class="quote">${e(v)} ${btn('cite:' + x.ids[i], '证据 ' + x.ids[i], 'link')}</div>`).join('')}`,
         )
         .join('') +
       [
         ['comparison', '来源比较'],
         ['application', '可以尝试'],
         ['uncertainty', '尚待验证'],
       ]
         .map(([k, title]) => `<h3>${title}</h3><p class="sub">${e(d[k])}</p>`)
         .join('') +
       '<small>模型归纳需复核。不同来源组也可能引用同一原始材料。</small>'
     : t.state === '预判完成'
       ? '仅检查了公开信息，未下载媒体。可选择学习方式继续。'
       : '当前无有效笔记，检查证据后可重新处理。'
 }</div>
 <section class="panel"><h2>引用与出处</h2>${t.refs.map((r) => `<div id="s${r.id}">${ref(r)}</div>`).join('')}</section></section>
 ${
   t.target
     ? `<section class="panel">${link(t.target.url, '查看指定来源')}</section>`
     : t.mode === 'web'
       ? `<section class="panel"><div class="between"><h2>候选资料 · ${t.candidates.length}</h2>${btn('attach:' + t.id, '补充视频链接', 'outline')}</div><div class="meta">继续搜索　${t.links.map(([name, url]) => link(url, name)).join('　')}</div>
 <p class="sub">仅线索的链接不会进入归纳。外部网站在点击后打开。</p>${t.candidates.map((c) => `<div class="line"><div class="copy">${link(c.url, c.title)}<small>${e(c.provider)} · ${e(c.reason)}</small></div>${c.learnable ? btn('learnlink:' + encodeURIComponent(c.url) + ':' + t.id, '学这条', 'link') : ''}${c.source ? btn('source:' + c.source, c.state, 'link') : chip(c.state)}</div>`).join('')}</section>`
       : ''
 }</div>`
}
function searchBar(label) {
  return `<div class="search"><input type="text" id="query" value="${e(q)}" placeholder="${e(label)}" aria-label="${e(label)}" maxlength="160">${btn('search', '搜索', 'primary', 'search')}${q ? btn('clear', '清除', 'outline') : ''}</div>`
}
function library(found) {
  const docs = state.docs.filter((x) => !q || x.title.toLowerCase().includes(q.toLowerCase()))
  return `<div class="flow">${searchBar('搜索标题、原文与视频片段')}
 ${q ? `<section class="panel"><h2>匹配的证据</h2>${found.map(ref).join('') || '<p>没有匹配的关键词。</p>'}</section>` : ''}
 <div class="between"><h2>资料 <small>${docs.length}</small></h2><div class="buttons">${btn('cache', '缓存管理', 'outline')}${btn('pick', '选择文件', 'link', 'upload')}</div></div><div class="sourceGrid">${docs.map((x) => docRow(x, true)).join('') || empty('library', '当前没有匹配的资料', '可导入本地视频、音频、文档和图片。')}</div></div>`
}
function retained(s, r) {
  const mime = s.clips?.[r.id]
  if (!mime) return ''
  const base = `/media/${scope}/${s.id}/`,
    video = mime.startsWith('video'),
    el = video ? 'video' : 'audio'
  return `<details class="preview-sample"><summary>回看引用片段 · 最多 6 秒</summary><${el} controls preload="none" ${video ? 'poster="' + base + 'poster-' + r.id + '"' : ''} src="${base}sample-${r.id}"></${el}></details>`
}
function timestamp(s, r) {
  if (r.start_ms == null) return e(r.locator)
  const title = fmt(r.start_ms) + ' – ' + fmt(r.end_ms)
  if (s.kind === '字幕' || s.released) {
    if (s.origin) {
      const u = new URL(s.origin.url)
      if (/(bilibili|youtube)\.com$/.test(u.hostname)) {
        u.searchParams.set('t', Math.floor(r.start_ms / 1000))
        return link(u, title)
      }
    }
    return title
  }
  return btn('seek:' + r.id, title, 'link', 'play')
}
function source(s) {
  const url = '/media/' + scope + '/' + s.id + '/play'
  const player = s.released
    ? '<p class="sub">完整缓存已释放，文字证据和已保存的片段仍可查看。</p>'
    : s.kind === '视频' || s.kind === '音频'
      ? `<${s.kind === '视频' ? 'video' : 'audio'} controls preload="metadata" id="player" src="${url}"></${s.kind === '视频' ? 'video' : 'audio'}>`
      : s.kind === '图片'
        ? `<img alt="资料图片" src="${url}">`
        : ''
  return `<div class="flow"><div class="between">${back()}<div class="buttons">${!s.released && s.kind === '视频' ? btn('deep:' + s.id, s.deep ? '复用镜头深读' : '开始镜头深读', 'outline') : ''}${btn('learn:' + s.id, '用这份资料学习', 'primary')}</div></div>
 <div class="details"><div class="stick panel viewer"><h2>${e(s.title)}</h2><small>来源 ${s.id} · ${s.kind} · ${s.total} 段证据</small>${player}
 ${s.origin ? `<div class="sub">${link(s.origin.url, '公开来源')} · ${e(s.origin.author)}　${e(s.origin.license)}</div>` : ''}
 ${!s.released && s.kind === '视频' ? '<p class="sub">点击右侧时间定位原片。视觉结论来自抽样，像素测量不能单独证明运镜或因果。</p>' : ''}
 ${s.items
   .filter((x) => x.extractor === 'adaptive-cuts')
   .map((r) => `<div class="quote">${e(r.body)}</div>`)
   .join('')}</div>
 <section class="panel"><div class="between"><h2>证据片段</h2><select id="kind" aria-label="证据类型"><option value="">全部类型</option>${s.deep ? '<option value="deep">镜头深读</option>' : ''}${[...new Set(s.items.map((x) => x.kind))].map((k) => `<option value="${k}">${names[k]}</option>`).join('')}</select></div>
 ${s.items.map((r) => `<div id="r${r.id}" data-kind="${r.kind}" data-deep="${r.deep}" class="ev"><div class="between"><div class="meta">${chip(names[r.kind])} #${r.id} ${r.deep ? ' · 深读' : ''}${r.extractor === 'reviewed' ? ' · 已修订' : ''}</div>${timestamp(s, r)}</div><p>${e(r.body)}</p>${retained(s, r)}${btn('correct:' + r.id, '修订证据', 'link')}</div>`).join('')}</section></div></div>`
}
function singleCard(c, withTitle = true) {
  return `<div class="panel"><div class="between"><div class="meta">${chip(statuses[c.state])} ${c.shared ? chip('已授权 Codex') : ''}<small>卡片 ${c.id} · ${c.groups} 个来源组</small></div>${btn('task:' + c.task, '任务 ' + c.task, 'link', 'right')}</div>${withTitle ? `<h3>${e(c.text)}</h3>` : ''}
 ${(c.compare || [])
   .map((id) => cardList.find((item) => item.id === id))
   .filter(Boolean)
   .map(
     (other) =>
       `<div class="notice warn">数字或措辞不同，建议核对　${e(other.text)} ${btn('task:' + other.task, '查看出处', 'link')}</div>`,
   )
   .join('')}
 <details ${c.state === 'contested' ? 'open' : ''}><summary>查看引用 · ${c.evidence.length}</summary>${c.evidence.map(ref).join('')}</details><div class="buttons">
 ${c.state !== 'reviewed' ? btn('decide:' + c.id + ':reviewed', '复核通过', 'outline') : btn('decide:' + c.id + ':draft', '撤回复核', 'outline')}
 ${c.state !== 'contested' ? btn('decide:' + c.id + ':contested', '标记存疑', 'link') : btn('task:' + c.task, '查看对照', 'link')}
 ${scope === 'mine' && c.state === 'reviewed' ? btn('decide:' + c.id + ':' + (c.shared ? 'private' : 'share'), c.shared ? '撤销授权' : '允许 Codex 查询', 'outline', 'lock') : ''}</div></div>`
}
function cardGroup(items) {
  const c = items[0]
  if (items.length === 1) return singleCard(c)
  return `<section class="panel"><div class="meta">${chip('相同结论')}<small>${items.length} 张卡 · ${c.independent} 个来源组 · 每张卡独立复核和授权</small></div><h3>${e(c.text)}</h3>
 <details ${items.some((x) => x.state === 'contested') ? 'open' : ''}><summary>展开各条引用与复核记录</summary>${items.map((x) => singleCard(x, false)).join('')}</details></section>`
}
function cards() {
  const visible = cardList.filter(
    (c) =>
      (!param || (param === 'conflict' ? c.state === 'contested' : c.task === Number(param))) &&
      (!q || c.text.toLowerCase().includes(q.toLowerCase())),
  )
  const groups = new Map()
  for (const c of visible) {
    const key = param || q ? c.id : c.group
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key).push(c)
  }
  return `<div class="flow">${searchBar('输入知识卡关键词')}<div class="between"><div class="buttons">${btn('cards', '全部 ' + state.cards, !param ? 'primary' : 'outline')}${btn('conflicts', '待核对 ' + state.contested, param === 'conflict' ? 'primary' : 'outline')}${param && param !== 'conflict' ? chip('任务 ' + param) : ''}</div>${btn('about', 'Codex 读取范围', 'link', 'lock')}</div>
 ${
   [...groups.values()].map(cardGroup).join('') ||
   empty('cards', '没有符合条件的知识卡', '已失效的证据不会继续用于查询。')
 }</div>`
}
function seek(id, scroll = true) {
  const r = sourceData.items.find((x) => x.id === Number(id)),
    p = $('#player')
  if (!r) return
  document.querySelectorAll('.ev').forEach((x) => x.classList.toggle('selected', x.id === 'r' + id))
  if (p && r.start_ms != null) p.currentTime = r.start_ms / 1000
  const sample = $('#r' + id + ' .preview-sample')
  if (!p && sample) sample.open = true
  if (scroll) $('#r' + id).scrollIntoView({ block: 'center' })
  else if (p && innerWidth < 920) p.scrollIntoView({ block: 'center' })
}
function modalSources() {
  if (!state.docs.length) return toast('请先导入一份资料。')
  show(
    '指定本地资料',
    `<p>勾选最多 12 份资料。不选时按主题检索全库。</p>${state.docs.map((s) => `<label><input type="checkbox" name="doc" value="${s.id}" ${filter.split(',').includes(String(s.id)) ? 'checked' : ''}>　${e(s.title)}</label>`).join('')}`,
    '使用所选',
    async (f) => {
      const ids = f.getAll('doc')
      if (ids.length > 12) throw Error('一次最多选择 12 份资料')
      filter = ids.join(',')
      await render()
    },
  )
}
async function render() {
  const id = ++gen,
    st = await api('state')
  if (id !== gen) return
  state = st
  bar()
  let output
  if (route === 'home') output = home()
  if (route === 'connections') output = await connections.loadPanel(param, id)
  if (route === 'jobs') output = jobs()
  if (route === 'library') output = library(q ? await api('search?q=' + encodeURIComponent(q)) : [])
  if (route === 'task') output = task(await api('task/' + param))
  if (route === 'source') {
    const item = await api('source/' + param)
    if (id !== gen) return
    sourceData = item
    output = source(item)
  }
  if (route === 'cards') {
    const list = await api('cards')
    if (id !== gen) return
    cardList = list
    output = cards()
  }
  if (id !== gen) return
  view.innerHTML = output
  if (route === 'source') {
    const p = $('#player')
    if (p) p.onerror = () => toast('浏览器无法播放，请检查原文件是否变化及编码支持。')
    if (segment) seek(segment)
  }
}
let trail = []
async function go(dest) {
  if (dest === 'back') {
    dest = trail.pop() || 'home'
  } else if (['source', 'task', 'cards'].includes(dest.split(':')[0]) && dest.includes(':'))
    trail.push([route, param, segment].join(':'))
  else trail = []
  const [r, a, b] = dest.split(':')
  route = r
  param = a || ''
  segment = b || ''
  q = ''
  window.scrollTo(0, 0)
  await render()
}
async function click(code) {
  const [op, a, b] = code.split(':'),
    i = Number(a)
  if (op === 'pc') return connections.action(a)
  if (op === 'learnlink') {
    const target = b ? state.history.find((x) => x.id === Number(b))?.goal || '' : draft
    return show(
      '学习指定链接',
      `<label>视频链接<input type="url" required name="url" maxlength="2000" placeholder="https://…" value="${e(a ? decodeURIComponent(a) : '')}"></label>
    <label>学习目标（可选）<textarea name="goal" rows="2" maxlength="180" placeholder="按顺序梳理主要知识点和操作步骤">${e(target)}</textarea></label>
    <label>学习方式　<select name="mode"><option value="auto">自动选择</option><option value="inspect">只做预判</option><option value="subtitle">仅字幕</option><option value="audio">仅音频</option><option value="video">视频与画面</option></select></label>
    <p class="sub">支持 B 站 BV 链接、YouTube 和 Internet Archive 单条公开内容。请确认你有权使用。目标仅用于本地分析，访问平台时不读取登录信息。</p>
    <small>自动选择会先找字幕，再找独立音轨，最后尝试视频。涉及画面时优先视频。仅字幕、仅音频不会自动下载整部视频。</small>`,
      '加入队列',
      (f) => run('link', Object.fromEntries(f), 'jobs'),
    )
  }
  if (op === 'cache') {
    const c = state.cache,
      policies = { normal: '普通', valuable: '高价值', keep: '收藏' }
    const rows = c.files
      .map(
        (r) =>
          `<div class="line"><div class="copy"><strong>${e(r.title)}</strong><small>${volume(r.size)} · ${r.state !== 'ready' ? '待完成，保留' : r.reason || (r.expires ? new Date(r.expires * 1000).toLocaleDateString() + ' 到期' : '长期保留')}</small></div>${
            r.sid
              ? `<select aria-label="保留方式 ${r.sid}" name="file${r.sid}">${Object.entries(policies)
                  .map(
                    ([k, v]) =>
                      `<option value="${k}" ${k === r.policy ? 'selected' : ''}>${v}</option>`,
                  )
                  .join('')}</select>`
              : ''
          }</div>`,
      )
      .join('')
    const before = scope
    return show(
      '缓存管理',
      `<p>完整缓存 ${volume(c.total)} / ${volume(c.limit)}　·　证据片段 ${volume(c.proofs)}</p>
    <small>普通保留 ${c.normal} 天，高价值保留 ${c.valuable} 天，收藏长期保留。学习成功后检查到期和容量，超限优先释放普通缓存。仅管理新版下载。原件、笔记和证据片段不参与清理。</small>
    <div class="cache-list">${rows || '<p>暂无托管缓存</p>'}</div>
    ${c.proposed ? `<label><input type="checkbox" name="sweep"> 保存后检查并清理到期或超限缓存，当前预计可释放 ${volume(c.proposed)}</label>` : ''}`,
      '保存',
      async (f) => {
        for (const r of c.files) {
          const policy = f.get('file' + r.sid)
          if (before !== scope) return
          if (policy && policy !== r.policy) await api('act', { op: 'retention', id: r.sid, policy })
        }
        if (before !== scope) return
        if (f.has('sweep')) return run('sweep')
        await render()
        toast('保留方式已保存')
      },
    )
  }
  if (op === 'more') {
    historySize += 30
    view.innerHTML = jobs()
    return
  }
  if (op === 'close') return modal.close()
  if (op === 'platforms') {
    const m = state.limits
    const rows = state.platforms
      .map((p) => {
        const labels = [
          p.search && '自动搜索',
          p.abstracts && '开放摘要',
          p.media && '开放视频',
          p.links && '链接导入',
          p.direct && '指定链接学习',
          p.shortcut && '网页入口',
          p.needs_key && '自动检索缺少密钥',
        ].filter(Boolean)
        return `<div class="line"><div class="copy"><strong>${e(p.name)}</strong><small>${e(labels.join(' · '))}</small></div>${chip(p.search ? '可检索' : '手动')}</div>`
      })
      .join('')
    return show(
      '平台与运行设置',
      `<p class="sub">按当前配置显示，不代表平台实时可用性。</p>${rows}<hr><h3>任务限制</h3><p>每次最多 ${m.candidates} 条候选，视频不超过 ${state.clipMB} MB、${m.duration / 60} 分钟。长视频每 ${m.chapter / 60} 分钟一章，每章默认抽样 ${m.samples} 组画面。队列最多等待 ${m.pending} 项，单项时限 ${m.timeout} 秒。</p><small>优先使用 CUDA 的显存阈值为 ${m.cuda} MiB。配置在 config/runtime.toml，可用 runtime.local.toml 覆盖，重启后生效。</small>`,
      '知道了',
      () => {},
    )
  }
  if (op === 'about')
    return show(
      '使用与隐私',
      '<p>本地资料、抽帧、转写和归纳保存在本机。联网学习会向启用的检索服务发送主题词。指定链接任务会访问所选平台，目标留在本机。</p><p>个人库的复核和授权是两个步骤。只有主动授权的卡片及引用片段能被只读 MCP 查询。查询结果可能进入 Codex 对话。撤回只影响后续查询。</p><p>遇到模型误判可修订证据，再重新处理任务。演示库不向 Codex 提供内容。</p>',
      '知道了',
      () => {},
    )
  if (op === 'stop')
    return show(
      '关闭本地工作台？',
      '<p>将停止本机工作台服务。资料和任务保留，Codex 的只读查询仍可使用。</p>',
      '关闭服务',
      async () => {
        await api('act', { op: 'stop' })
        state = null
        sessionStorage.removeItem('desk')
        document.body.innerHTML = empty(
          'lock',
          '已关闭本地工作台',
          '可关闭这个标签页。需要使用时，双击工作台启动器。',
        )
      },
    )
  if (op === 'scope') {
    if (scope === a) return
    sessionStorage.setItem('scope', a)
    scope = a
    mode = 'notes'
    filter = ''
    draft = ''
    cardList = []
    sourceData = null
    view.textContent = '正在切换…'
    return go('home')
  }
  if (op === 'mode') {
    mode = a
    view.querySelector('.hero').outerHTML = composer()
    return
  }
  if (op === 'select') return modalSources()
  if (op === 'pick')
    return show(
      '导入到' + (scope === 'demo' ? '演示库' : '个人库'),
      '<p>在系统窗口中选择文件，原文件保留在原位置。每次最多 20 个文件。</p><label><input type="checkbox" name="vision" checked> 识别画面和文字（视频会同时转写）</label><p class="sub">取消勾选后，视频只处理语音。长视频导入后，选择「用这份资料学习」即可逐章归纳。切换导入模式会替换该路径的当前证据。</p>',
      '选择文件',
      (f) => run('pick', { vision: f.has('vision') }, 'jobs'),
    )
  if (op === 'start') {
    draft = $('#goal').value.trim()
    if (!draft) return $('#goal').focus()
    const op = mode === 'notes' ? 'notes' : $('#clip').value
    await run(
      op,
      {
        goal: draft,
        ids: op === 'notes' && filter ? filter.split(',').map(Number) : [],
        refresh: !!$('#refresh')?.checked,
      },
      'jobs',
    )
    draft = ''
    filter = ''
    return
  }
  if (op === 'learn') {
    mode = 'notes'
    filter = a
    await go('home')
    return $('#goal').focus()
  }
  if (op === 'search' || op === 'clear') {
    q = op === 'search' ? $('#query').value.trim() : ''
    return render()
  }
  if (op === 'conflicts') return go('cards:conflict')
  if (op === 'taskcards') return go('cards:' + a)
  if (op === 'seek') return seek(a, false)
  if (op === 'cite') {
    const dest = $('#s' + i)
    document.querySelectorAll('.ev').forEach((x) => x.classList.remove('selected'))
    dest?.firstElementChild.classList.add('selected')
    return dest?.scrollIntoView({ block: 'center' })
  }
  if (op === 'correct') {
    const r = sourceData.items.find((x) => x.id === i)
    return show(
      '修订证据 #' + i,
      `<p>引用旧内容的卡片会退出检索，重新归纳后可再次复核。</p><textarea name="body" rows="5" required maxlength="1800">${e(r.body)}</textarea><label>核实依据</label><input type="text" name="reason" required maxlength="500">`,
      '保存修订',
      (f) => run('correct', { id: i, text: f.get('body'), reason: f.get('reason') }),
    )
  }
  if (op === 'attach')
    return show(
      '补充视频候选',
      '<p>支持 ' +
        e(
          state.platforms
            .filter((x) => x.links)
            .map((x) => x.name)
            .join('、'),
        ) +
        '。每行一个完整视频链接，可在链接前加标题。保留为线索，不自动下载。</p><textarea name="links" rows="6" required maxlength="12000"></textarea>',
      '保存链接',
      (f) => run('attach', { mid: i, links: f.get('links') }),
    )
  if (op === 'decide') {
    const c = cardList.find((x) => x.id === i)
    const save = () => run('decide', { mid: c.task, cid: i, action: b, seal: c.seal })
    if (['share', 'reviewed'].includes(b))
      return show(
        b === 'share' ? '允许 Codex 读取这张卡？' : '确认已核对原始证据？',
        `<p>${e(c.text)}</p>${c.evidence.map((r) => `<div class="quote">${e(r.body.slice(0, 360))}</div>`).join('')}<p>${b === 'share' ? '授权后，上述内容可被 Codex 查询并进入对话。可随时撤回后续访问。' : '请检查引用是否直接支持结论。通过复核不会自动授权。'}</p>`,
        b === 'share' ? '确认授权' : '复核通过',
        save,
      )
    return save()
  }
  if (['retry', 'resume'].includes(op)) {
    const online =
      op === 'retry'
        ? state.history.find((t) => t.id === i)?.mode === 'web'
        : ['study', 'link', 'retry'].includes(state.jobs.find((j) => j.id === i)?.kind)
    return show(
      '重新处理任务',
      `<p>${online ? '原任务可能再次向公开服务发送检索词。' : '将按原设置重新执行。'}重新归纳会生成新卡片，旧卡和授权不再生效。</p>`,
      '继续',
      () => run(op, { ids: [i] }, 'jobs'),
    )
  }
  if (['deep', 'cancel'].includes(op)) return run(op, { ids: [i] }, 'jobs')
  if (op in nav || ['back', 'source', 'task'].includes(op)) return go(code)
}
document.addEventListener('click', (ev) => {
  const el = ev.target.closest('button[data-do]')
  if (el) click(el.dataset.do).catch((err) => toast(err.message))
})
document.addEventListener('input', (ev) => {
  if (ev.target.id === 'goal') draft = ev.target.value
})
document.addEventListener('keydown', (ev) => {
  if (ev.target.id === 'query' && ev.key === 'Enter') click('search').catch((err) => toast(err.message))
})
document.addEventListener('change', (ev) => {
  if (ev.target.id === 'kind')
    document.querySelectorAll('[data-kind]').forEach((x) => {
      const k = ev.target.value
      x.hidden = k === 'deep' ? x.dataset.deep !== '1' : !!k && x.dataset.kind !== k
    })
})
let polling = false
setInterval(async () => {
  if (polling || !state || modal.open || !['home', 'jobs'].includes(route) || document.hidden) return
  if (
    route === 'home' &&
    (!state.jobs.some((j) => ['等待中', '运行中'].includes(j.state)) ||
      document.activeElement.id === 'goal' ||
      mode !== 'notes')
  )
    return
  const before = gen
  polling = true
  try {
    const now = await api('queue')
    if (before !== gen || modal.open) return
    if (!now.jobs) {
      state.worker = now.worker
      if (route === 'jobs') view.innerHTML = jobs()
      return
    }
    if (JSON.stringify(now.jobs) !== JSON.stringify(state.jobs)) await render()
    else if (JSON.stringify(now.worker) !== JSON.stringify(state.worker)) {
      state.worker = now.worker
      if (route === 'jobs') view.innerHTML = jobs()
    }
  } catch (err) {
    if (route === 'jobs') toast(err.message)
  } finally {
    polling = false
  }
}, 2600)
render().catch((err) => {
  view.textContent = err.message
})
