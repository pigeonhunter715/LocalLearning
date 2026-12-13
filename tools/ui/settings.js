'use strict'

const settingsCenter = (() => {
  const groups = {
    sources: ['平台管理', 'world'],
    learn: ['学习设置', 'cards'],
    models: ['模型与性能', 'controls'],
    storage: ['存储与维护', 'library'],
  }
  const headings = {
    learn: ['联网学习与分章', '限制每次检索和下载的规模。超过章节长度的视频会分章处理。'],
    models: [
      '资源与任务队列',
      '同一时间运行一个重任务。线程数控制模型内部并行度，任务总时限包含下载和分析。',
    ],
    storage: [
      '缓存与保留策略',
      '每个资料库单独计算。成功学习后检查过期和容量，收藏与手动导入的原件始终保留。',
    ],
  }
  let data,
    group,
    editing,
    baseline,
    busy = false
  const tabs = () =>
    `<div class="sc-tabs" role="group" aria-label="设置分类">${Object.entries(groups)
      .map(
        ([k, [name, ico]]) =>
          `<button data-do="connections:@${k}" aria-pressed="${group === k}">${icon(ico)}${name}</button>`,
      )
      .join('')}</div>`
  const value = (x, key) => Number((x[key] / x.scale).toFixed(8))
  function field(x) {
    const lo = value(x, 'low'),
      hi = value(x, 'high')
    return `<label class="sc-field"><span>${e(x.title)}</span><span class="sc-control">
      <input type="number" name="${e(x.name)}" min="${lo}" max="${hi}" step="${x.scale === 1 ? 1 : 'any'}" required value="${value(x, 'value')}" aria-label="${e(x.title)}">
      <small>${e(x.unit)}</small></span>
      <small>${lo.toLocaleString()} – ${hi.toLocaleString()}　·　默认 ${value(x, 'default')}</small></label>`
  }
  function models() {
    return `<section class="panel"><h2>本地模型</h2><p>从 models 目录识别配套文件。切换后用于新任务，旧笔记保留原结果。</p><div class="sc-grid sc-models">
      ${data.models
        .map(
          (x) => `<label class="sc-field"><span>${e(x.title)}</span>
         <select name="${e(x.name)}" aria-label="${e(x.title)}">${[...new Set([x.default, ...x.choices, x.value])].map((v) => `<option value="${e(v)}" ${x.value === v ? 'selected' : ''}>${e(v.split('/').at(-1))}${v === x.default ? '（默认）' : ''}</option>`).join('')}</select>
         <small>${e(x.revision)}　·　${1 + x.choices.length} 个可选</small></label>`,
        )
        .join('')}
      </div></section>`
  }
  function storage() {
    const d = data.disk,
      c = state.cache
    return `<section class="panel sc-disk">
      <div class="between"><h2>${scope === 'mine' ? '个人库' : '演示库'} · 存储空间</h2>${btn('cache', '管理缓存', 'outline', 'library')}</div>
      <div class="sc-path">${e(d.home)}</div>
      <progress value="${d.total - d.free}" max="${d.total}" aria-label="磁盘已用空间"></progress>
      <div class="between"><small>磁盘可用 ${volume(d.free)} / ${volume(d.total)}</small><small>本库缓存 ${volume(c.total)}　·　证据片段 ${volume(c.proofs)}</small></div>
      <div class="sc-backup"><div><h3>本机备份</h3><p>两个资料库、队列、托管媒体与报告。凭据和本机覆盖设置除外。</p><small>${e(d.backup)}</small></div>${btn('sc:backup', '创建备份', 'outline', 'lock')}</div><div id="sc-backup-result" role="status"></div>
    </section>`
  }
  function runtime() {
    const [title, detail] = headings[group]
    return `<div class="sc-panels">
      ${group === 'models' ? models() : group === 'storage' ? storage() : ''}
      <section class="panel"><h2>${title}</h2><p>${detail}</p>
      <div class="sc-grid">${data.fields.map(field).join('')}</div>
      </section>
      <div class="sc-save"><small id="sc-status" role="status">两个资料库共用，保存后对新任务生效。</small>
      <div class="buttons">${btn('sc:reset', '恢复本页默认', 'link')}${btn('sc:save', '保存设置', 'primary', 'check')}</div></div></div>`
  }
  const entry = (name, title, placeholder, required = false) =>
    `<label class="sc-field"><span>${title}</span><input type="text" autocomplete="off" name="${name}" maxlength="${name === 'name' ? 32 : 500}" placeholder="${e(placeholder)}" ${required ? 'required' : ''}></label>`
  function form(p) {
    return `<section class="panel sc-custom"><div class="between"><h2>${p ? '编辑平台' : '自定义平台'}</h2>${p ? '' : `<label class="sc-file">${icon('upload', 16)} 导入 JSON<input type="file" accept=".json,application/json" id="sc-file"></label>`}</div>
      <p>填写公开 HTTPS 模板，不要填密码、Cookie、密钥或签名链接。</p>
      <div class="sc-fields">
      ${entry('name', '平台名称', '例如 Vimeo', true)}
      ${entry('link', '视频链接模板', 'https://vimeo.com/{id}', true)}
      <small>用 {id} 代替视频编号。支持字母、数字、下划线和短横线。只保存候选，不下载媒体。</small>
      ${entry('web', '网页搜索模板（可选）', 'https://vimeo.com/search?q={q}')}
      <small>用 {q} 代替搜索词，在联网学习报告里打开搜索页。</small>
      </div>
      <details id="sc-api"><summary>公开 JSON 搜索接口（可选）</summary>
      <p>仅支持无需账号的 HTTPS GET。保存后可测试，开启自动搜索才会向接口发送学习主题。</p>
      ${entry('api', '搜索接口模板', 'https://api.example.org/videos?q={q}')}
      <div class="sc-grid">${entry('items', '列表字段', '例如 data.items，根数组留空')}${entry('identifier', '编号字段', 'id')}${entry('title', '标题字段', 'title')}${entry('author', '作者字段（可选）', '例如 user.name')}</div>
      </details>
      <div class="sc-example" id="sc-example"></div>
      <div class="sc-save"><small id="sc-status" role="status">新建或编辑后，自动搜索默认关闭。</small>
      <div class="buttons">${btn(p ? 'connections:' + p.code : 'sc:add', '取消', 'link')}${btn('sc:store', p ? '保存平台' : '添加平台', 'primary', 'check')}</div></div></section>`
  }
  function catalog() {
    const list = (plugin) =>
      data.items
        .filter((p) => !p.spec && p.plugin === plugin)
        .map(
          (p) =>
            `<div class="sc-row"><div><b>${e(p.name)}</b><small>${[p.searchable && '自动搜索', p.links && '链接识别', p.direct && '指定链接学习', p.abstracts && '开放摘要'].filter(Boolean).join(' · ')}</small></div>
      ${p.enabled ? btn('connections:' + p.code, '已启用 · 管理', 'link') : p.allowed ? btn('sc:enable:' + p.code, '启用', 'outline') : chip('本机已限制')}</div>`,
        )
        .join('')
    return `<div class="sc-add"><div class="between"><h2>添加平台</h2>${btn('connections', '返回平台管理', 'link', 'back')}</div>
      <div class="sc-add-grid">
        <section class="panel sc-built"><h2>内置平台库</h2><p>直接启用已安装的适配器。</p>${list(false)}</section>
        <div class="sc-panels">
        <section class="panel"><h2>自定义平台</h2><p>配置链接规则、网页搜索或公开 JSON 接口，无需编程。</p>
        ${data.custom ? `<div class="buttons">${btn('sc:new', '填写模板', 'primary', 'plus')}${btn('sc:vimeo', '用 Vimeo 示例', 'outline')}</div>` : '<small>本机配置已关闭自定义来源。</small>'}</section>
        <section class="panel"><h2>扩展插件</h2><p>导入本地 JSON 模板，核对内容后保存。涉及登录或媒体下载的插件需开发者在本机注册。</p>
        ${data.custom ? btn('sc:import', '导入 JSON 模板', 'outline', 'upload') : ''}
        ${list(true) || '<small class="sc-empty">尚无已注册的扩展插件</small>'}
        <details><summary>如何注册自定义适配器</summary><p>在 tools/platforms/extensions.py 中导入可信适配器并加入 PLUGINS，在配置文件的 search.enabled 中添加编号，重启工作台。媒体能力需另行注册。详见项目内的《开发与维护》。</p></details></section>
        </div></div></div>`
  }
  async function page(code, id) {
    const tab = code.startsWith('@') ? code.slice(1) : ''
    group = Object.hasOwn(headings, tab) ? tab : 'sources'
    let html
    if (group !== 'sources') {
      const response = await api('settings?group=' + group)
      if (id !== gen) return ''
      data = response
      html = runtime()
    } else if (['add', 'new', 'vimeo', 'edit', 'import'].includes(tab)) {
      const response = await api('platforms')
      if (id !== gen) return ''
      data = response
      editing = tab === 'edit' ? data.items.find((x) => x.code === segment && x.spec) : null
      if (tab === 'edit' && !editing) throw Error('平台已移除，请重新选择。')
      html = tab === 'add' ? catalog() : form(editing)
    } else {
      html = await connections.loadPanel(tab ? '' : code, id)
    }
    return `<div class="sc-shell">${tabs()}${html}</div>`
  }
  const fields = () => [...document.querySelectorAll('.sc-field [name]')]
  const snapshot = () => JSON.stringify(fields().map((el) => el.value))
  function fill(values) {
    for (const el of fields()) el.value = values[el.name] ?? ''
    $('#sc-api').open = !!values.api
    for (const name of ['identifier', 'title']) {
      const input = $('.sc-custom [name=' + name + ']')
      if (!input.value) input.value = name === 'identifier' ? 'id' : 'title'
    }
    preview()
  }
  function preview() {
    const example = $('#sc-example')
    if (!example) return
    const link = $('.sc-custom [name=link]').value
    example.textContent = link.includes('{id}') ? '示例链接　' + link.replace('{id}', '123456') : ''
  }
  function mount() {
    const file = $('#sc-file')
    if ($('.sc-custom')) {
      fill(
        editing?.spec ||
          (param === '@vimeo'
            ? {
                name: 'Vimeo',
                link: 'https://vimeo.com/{id}',
                web: 'https://vimeo.com/search?q={q}',
              }
            : { identifier: 'id', title: 'title' }),
      )
      if (file)
        file.onchange = async () => {
          const f = file.files[0]
          if (!f) return
          try {
            if (f.size > 16000) throw Error()
            const obj = JSON.parse(await f.text())
            if (!file.isConnected) return
            if (
              !obj?.name ||
              !obj.link ||
              Object.keys(obj).some(
                (k) => !fields().some((el) => el.name === k) || typeof obj[k] !== 'string',
              )
            )
              throw Error()
            fill(obj)
            status('已导入，请核对链接和接口域名后再保存。')
          } catch {
            if (file.isConnected) status('请选择不超过 16 KB 的平台 JSON 模板。', true)
          } finally {
            file.value = ''
          }
        }
    }
    baseline = snapshot()
    if (param === '@import') file?.click()
  }
  function status(text, error = false) {
    const target = $('#sc-status')
    if (target) {
      target.textContent = text
      target.classList.toggle('sc-error', error)
    }
  }
  function leave() {
    return (
      route !== 'connections' ||
      !fields().length ||
      snapshot() === baseline ||
      window.confirm('放弃尚未保存的修改？')
    )
  }
  async function persist(op) {
    const before = gen
    if (busy) return
    busy = true
    try {
      const values = {}
      if (op !== 'reset') {
        for (const el of fields()) {
          if (!el.reportValidity()) return
          if (op === 'store') {
            values[el.name] = el.value.trim()
            continue
          }
          const item = data.fields.find((x) => x.name === el.name)
          if (item) {
            const num = Number(el.value) * item.scale
            if (Math.abs(num - Math.round(num)) > 0.0001)
              throw Error('请将时长精确到整秒、文件大小精确到整字节。')
            if (Math.round(num) !== item.value) values[el.name] = Math.round(num)
          } else if (data.models.find((x) => x.name === el.name).value !== el.value)
            values[el.name] = el.value
        }
        if (!Object.keys(values).length) return status('当前设置已保存。')
      }
      const result =
        op === 'store'
          ? await api('platforms', {
              op: 'save_custom',
              code: editing?.code,
              revision: editing?.revision,
              spec: values,
            })
          : await api('settings', { op, group, version: data.version, values })
      if (before !== gen) return
      baseline = snapshot()
      if (result.code) await go('connections:' + result.code)
      else await render()
      toast(result.message)
    } catch (err) {
      if (before === gen) status(err.message, true)
    } finally {
      busy = false
    }
  }
  async function action(op, code) {
    if (['new', 'vimeo', 'import', 'add', 'edit'].includes(op))
      return go('connections:@' + op + (code ? ':' + code : ''))
    if (op === 'enable') {
      await api('platforms', { op: 'enabled', code, value: true })
      return go('connections:' + code)
    }
    if (op === 'save' || op === 'store') return persist(op)
    if (op === 'reset')
      return show(
        '恢复本页默认设置？',
        '<p>清除本页的界面覆盖值，沿用本机配置文件。其他分组和资料保持原样。</p>',
        '恢复默认',
        () => persist('reset'),
      )
    if (op === 'backup')
      return show(
        '创建并校验本机备份？',
        '<p>将复制两个资料库、队列、托管媒体、暂存结果、样例和报告。备份为明文，存放在同一磁盘，请预留空间并等待完成。</p>',
        '创建备份',
        async () => {
          const box = $('#sc-backup-result'),
            b = $('[data-do="sc:backup"]')
          b.disabled = true
          box.textContent = '正在创建并校验备份…'
          try {
            const result = await api('settings', { op: 'backup' })
            box.textContent = result.message + ' ' + result.path
            toast(result.message)
          } catch (err) {
            box.textContent = err.message
          } finally {
            b.disabled = false
          }
        },
      )
  }
  document.addEventListener('input', (ev) => {
    if (!ev.target.closest('.sc-field')) return
    preview()
    status('修改尚未保存。')
  })
  return { page, mount, action, leave }
})()
