// DEL-02：先构建到 .dist-next，校验通过后原子切换 dist。
// 任何构建/校验失败都不会触碰现有 dist，上一可运行版本继续由 B02 提供服务。
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const nextDir = path.join(root, '.dist-next')
const prevDir = path.join(root, '.dist-prev')
const distDir = path.join(root, 'dist')
const npm = process.platform === 'win32' ? 'npm.cmd' : 'npm'

const remove = (target) => fs.rmSync(target, { recursive: true, force: true })

function validateBuild(dir) {
  const index = path.join(dir, 'index.html')
  if (!fs.existsSync(index)) throw new Error('构建产物缺少 index.html')
  const html = fs.readFileSync(index, 'utf8')
  const references = [...html.matchAll(/(?:src|href)="\/?([^"]+\.(?:js|css))"/g)]
    .map((match) => match[1])
  if (!references.length) throw new Error('index.html 未引用任何构建资源，疑似构建不完整')
  for (const reference of references) {
    const asset = path.join(dir, reference.replace(/^\//, ''))
    if (!fs.existsSync(asset) || fs.statSync(asset).size === 0) {
      throw new Error(`index.html 引用的资源缺失或为空: ${reference}`)
    }
  }
  return references
}

function fingerprint(dir) {
  const digest = createHash('sha256')
  let count = 0
  const walk = (current) => {
    for (const entry of fs.readdirSync(current, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      const full = path.join(current, entry.name)
      if (entry.isDirectory()) {
        walk(full)
      } else if (entry.isFile()) {
        digest.update(path.relative(dir, full).split(path.sep).join('/'))
        digest.update(fs.readFileSync(full))
        count += 1
      }
    }
  }
  walk(dir)
  return { version: digest.digest('hex').slice(0, 12), fileCount: count }
}

function swap() {
  const hadDist = fs.existsSync(distDir)
  remove(prevDir)
  if (hadDist) fs.renameSync(distDir, prevDir)
  try {
    fs.renameSync(nextDir, distDir)
  } catch (error) {
    if (hadDist && fs.existsSync(prevDir) && !fs.existsSync(distDir)) {
      fs.renameSync(prevDir, distDir)
    }
    throw error
  }
  remove(prevDir)
}

try {
  remove(nextDir)
  const npmCli = process.env.npm_execpath
  const command = npmCli ? process.execPath : npm
  const args = npmCli
    ? [npmCli, 'run', 'build', '--', '--outDir', '.dist-next']
    : ['run', 'build', '--', '--outDir', '.dist-next']
  execFileSync(command, args, { cwd: root, stdio: 'inherit' })
  validateBuild(nextDir)
  const { version, fileCount } = fingerprint(nextDir)
  const builtAt = new Date().toISOString()
  fs.writeFileSync(
    path.join(nextDir, 'build-info.json'),
    JSON.stringify({ version, built_at: builtAt, file_count: fileCount }, null, 2),
    'utf8',
  )
  swap()
  console.log(`[publish] dist 已更新: version=${version} built_at=${builtAt} files=${fileCount}`)
} catch (error) {
  console.error(`[publish] 发布失败，保留上一可运行版本: ${error.message}`)
  process.exitCode = 1
}
