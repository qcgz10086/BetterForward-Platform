const project = 'qcgz10086/BetterForward-Platform'
const repo = 'https://api.github.com/repos/' + project
const isCommit = (sha) => typeof sha === 'string' && /^[0-9a-f]{40}$/.test(sha)
const isDoc = (path) => typeof path === 'string' && /^(?:docs\/.+|(?:cloudflare\/)?README(?:_[\w-]+)?)\.md$/i.test(path)

async function readBuild(assets) {
  try {
    const response = await assets.fetch('https://assets.local/version.json')
    if (response.ok) return await response.json()
  } catch {
    // 旧部署可能缺少版本文件或返回控制台首页。
  }
}

async function github(request, url) {
  const response = await request(url, {
    headers: { 'User-Agent': 'BetterForward' },
    signal: AbortSignal.timeout(4000),
    cache: 'no-store',
  })
  if (response.ok) return response
  const limited = response.status === 429 || (response.status === 403 &&
    (response.headers.get('x-ratelimit-remaining') === '0' || response.headers.has('retry-after')))
  await response.body?.cancel()
  throw new Error(limited ? 'rate_limit' : 'http_' + response.status)
}

async function latestCommit(request, result) {
  const query = '?deployed=' + result.deployed
  try {
    const response = await github(request, repo + '/git/ref/heads/main' + query)
    const sha = (await response.json()).object?.sha
    if (isCommit(sha)) return sha
    result.apiIssue = 'invalid'
  } catch (error) {
    result.apiIssue = /^(rate_limit|http_\d{3})$/.test(error.message) ? error.message : 'network'
  }

  // GitHub 的公开提交订阅使用独立于 REST API 的域名。只读取首条记录的完整提交号。
  const feed = await github(request, 'https://github.com/' + project + '/commits/main.atom' + query)
  const xml = await feed.text()
  const first = xml.match(/<entry>\s*<id>tag:github\.com,2008:Grit::Commit\/([0-9a-f]{40})<\/id>/)
  if (!xml.includes('<id>tag:github.com,2008:/' + project + '/commits/main</id>') ||
      !first || first.index !== xml.indexOf('<entry>')) return ''
  return first[1]
}

export async function checkVersion(assets, request = fetch) {
  const build = await readBuild(assets)
  const deployed = isCommit(build?.commit) ? build.commit : ''
  const current = typeof build?.version === 'string' ? build.version : '未知版本'
  const result = { current, deployed, branch: 'main', latest: '', same: null }
  if (!deployed) return { ...result, status: 'unmarked' }

  try {
    const latest = await latestCommit(request, result)
    if (!isCommit(latest)) return { ...result, status: 'unavailable' }
    result.latest = latest
    if (latest === deployed) return { ...result, status: 'current', same: true }

    if (result.apiIssue === 'rate_limit') return { ...result, status: 'different', same: false }
    const response = await github(request, repo + '/compare/' + deployed + '...' + latest + '?per_page=1')
    const { status, files } = await response.json()
    if (status === 'behind') return { ...result, status: 'ahead', same: false }
    if (status === 'diverged') return { ...result, status: 'different', same: false }
    if (status !== 'ahead' || !Array.isArray(files) || !files.length)
      return { ...result, status: 'unavailable' }
    const docsOnly = files.every((file) =>
      isDoc(file.filename) && (file.status !== 'renamed' || isDoc(file.previous_filename)),
    )
    // GitHub 最多返回 300 个文件，达到上限时无法确认其余文件是否都是文档。
    if (docsOnly && files.length >= 300) return { ...result, status: 'unavailable' }
    return { ...result, status: docsOnly ? 'docs' : 'update', same: false }
  } catch {
    if (result.latest) return { ...result, status: 'different', same: false }
    return { ...result, status: 'unavailable' }
  }
}
