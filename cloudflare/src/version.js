const repo = 'https://api.github.com/repos/qcgz10086/BetterForward-Platform'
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

export async function checkVersion(assets, request = fetch) {
  const build = await readBuild(assets)
  const deployed = isCommit(build?.commit) ? build.commit : ''
  const current = typeof build?.version === 'string' ? build.version : '未知版本'
  const result = { current, deployed, branch: 'main', latest: '', same: null }
  if (!deployed) return { ...result, status: 'unmarked' }

  const signal = AbortSignal.timeout(6000)
  async function github(path) {
    const response = await request(repo + path, { headers: { 'User-Agent': 'BetterForward' }, signal })
    if (!response.ok) throw new Error('GitHub ' + response.status)
    return response.json()
  }
  try {
    // 新部署首次检查时，避免复用上一版查询 main 的缓存。
    const latest = (await github('/git/ref/heads/main?deployed=' + deployed)).object?.sha
    if (!isCommit(latest)) return { ...result, status: 'unavailable' }
    result.latest = latest
    if (latest === deployed) return { ...result, status: 'current', same: true }

    const { status, files } = await github('/compare/' + deployed + '...' + latest + '?per_page=1')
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
    return { ...result, status: 'unavailable' }
  }
}
