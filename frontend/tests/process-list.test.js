import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {createSSRApp} from 'vue'
import {renderToString} from '@vue/server-renderer'

// 进程行的样式块按选择器取出，用于核对长进程名靠换行而不是省略号收尾。
function block(css, selector) {
  const hit = css.match(new RegExp(selector.replaceAll('.', '\\.') + '\\{([^}]*)\\}'))
  return hit ? hit[1] : ''
}

test('长进程名的完整文本直接渲染在行内', async () => {
  const plugins = [{name: 'test-tooltip', enforce: 'pre', load(id) { if (id.replaceAll('\\', '/').endsWith('/src/tip.js')) return 'export const tip={getSSRProps(){return {}}}' }}]
  const server = await createServer({root: fileURLToPath(new URL('..', import.meta.url)), plugins, optimizeDeps: {noDiscovery: true, include: []}, server: {middlewareMode: true, hmr: false}})
  try {
    const {default: ProcessList} = await server.ssrLoadModule('/src/ProcessList.vue')
    const mine = 'STMetaRAFTFusionReliabilityV3(GLA)_seed_43_消融对照_20261228a@BasicTS'
    const other = '/data1/lingyue/MemRec-main/.venv-vllm/bin/python'
    const list = [{pid: 1327508, user: 'tanzixin', proc: mine, training: true}, {pid: 2234034, user: 'lingyue', proc: other, training: false}]
    const html = await renderToString(createSSRApp(ProcessList, {list, current: 'tanzixin'}))
    assert.ok(html.includes(mine))
    assert.ok(html.includes(other))
    // 自己的行和其他人的行共用同一套行结构，只换底色与左侧色条。
    assert.match(html, /class="proc-line proc-mine"/)
    assert.match(html, /class="proc-line proc-other"/)
    assert.match(html, /class="proc-user"/)
    assert.match(html, /class="proc-name"/)
  } finally {
    await server.close()
  }
})

test('进程行样式允许换行，用户名和进程名不再用省略号截断', async () => {
  const css = await readFile(new URL('../src/style.css', import.meta.url), 'utf8')
  const line = block(css, '.proc-line')
  assert.match(line, /flex-wrap:wrap/)
  assert.doesNotMatch(line, /white-space:nowrap/)
  const name = block(css, '.proc-line .proc-name')
  assert.match(name, /overflow-wrap:anywhere/)
  assert.doesNotMatch(name, /text-overflow:ellipsis/)
  assert.doesNotMatch(name, /overflow:hidden/)
  const user = block(css, '.proc-line .proc-user')
  assert.doesNotMatch(user, /text-overflow:ellipsis/)
  assert.doesNotMatch(user, /max-width:\d/)
})
