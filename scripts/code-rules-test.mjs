// Self-check for the lint rules. Lints good and bad samples as strings and fails if a rule stops working.
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { ESLint } from 'eslint'

const eslint = new ESLint({ cwd: fileURLToPath(new URL('..', import.meta.url)) })

const goodComponentCode = `type HeroStageProps = { isSettled: boolean }

export function HeroStage({ isSettled }: HeroStageProps) {
  return <div hidden={!isSettled} />
}
`
const goodSceneCode = `import { Canvas } from '@react-three/fiber'

export function SceneA() {
  return <Canvas />
}
`
const dynamicSceneCode = `export function loadSceneAsync() {
  return import('../scenes/SceneA')
}
`
const heroStageCode = `export function HeroStage() {
  return <div />
}
`
const pageWith3dCode = `import { Canvas } from '@react-three/fiber'

export function HeroStage() {
  return <Canvas />
}
`
const staticSceneCode = `import { SceneA } from './scenes/SceneA'

export function App() {
  return <SceneA />
}
`
const sceneWithPageCode = `import { HeroStage } from '../components/HeroStage'

export function SceneA() {
  return <HeroStage />
}
`
const fourParameterCode = `export function addOffsets(first: number, second: number, third: number, fourth: number) {
  return first + second + third + fourth
}
`
const deepBlockCode = `export function findDepth(isDeep: boolean) {
  if (isDeep) {
    if (isDeep) {
      if (isDeep) {
        if (isDeep) return 1
      }
    }
  }
  return 0
}
`
const longFunctionCode = `export function countLines() {
  let lineCount = 0
${'  lineCount += 1\n'.repeat(60)}  return lineCount
}
`
const longFileCode = Array.from({ length: 301 }, (unused, index) => `export const line${index} = ${index}\n`).join('')
const branchyCode = `export function countMatches(score: number) {
  let matchCount = 0
${'  if (score > 0) matchCount += 1\n'.repeat(10)}  return matchCount
}
`

// [sample name, file path, code, expected rule IDs]
const samples = [
  ['good component', 'src/components/HeroStage.tsx', goodComponentCode, []],
  ['good scene with 3D', 'src/scenes/SceneA.tsx', goodSceneCode, []],
  ['good script', 'scripts/capture-stills.mjs', 'export const POINT_COUNT = 3\n', []],
  ['import() of a scene', 'src/components/loadScene.ts', dynamicSceneCode, []],
  ['component file name', 'src/components/hero_stage.tsx', heroStageCode, ['local/file-name']],
  ['script file name', 'scripts/captureStills.mjs', 'export const POINT_COUNT = 3\n', ['local/file-name']],
  ['short name', 'src/sample.ts', 'export const pt = 1\n', ['id-length']],
  ['denied name', 'src/sample.ts', 'export const data = 1\n', ['id-denylist']],
  ['async function name', 'src/sample.ts', 'export async function loadScene() {}\n', ['no-restricted-syntax']],
  ['async arrow name', 'scripts/sample.mjs', 'export const captureStill = async () => 1\n', ['no-restricted-syntax']],
  ['class', 'src/sample.ts', 'export class SceneStore {}\n', ['no-restricted-syntax']],
  ['3D import in page code', 'src/components/HeroStage.tsx', pageWith3dCode, ['no-restricted-imports']],
  ['static scene import', 'src/App.tsx', staticSceneCode, ['no-restricted-imports']],
  ['page import in a scene', 'src/scenes/SceneA.tsx', sceneWithPageCode, ['no-restricted-imports']],
  ['4 parameters', 'src/sample.ts', fourParameterCode, ['max-params']],
  ['type name', 'src/sample.ts', 'export type stage_props = { title: string }\n', ['@typescript-eslint/naming-convention']],
  ['long file', 'src/sample.ts', longFileCode, ['max-lines']],
  ['long function', 'src/sample.ts', longFunctionCode, ['max-lines-per-function']],
  ['complexity', 'src/sample.ts', branchyCode, ['complexity']],
  ['block depth', 'src/sample.ts', deepBlockCode, ['max-depth']],
]

async function assertSampleRulesAsync([sampleName, filePath, code, expectedRuleIds]) {
  const [lintResult] = await eslint.lintText(code, { filePath })
  const foundRuleIds = [...new Set(lintResult.messages.map((message) => message.ruleId))].sort()
  assert.deepEqual(foundRuleIds, expectedRuleIds, `${sampleName} (${filePath}): ${JSON.stringify(lintResult.messages)}`)
}

await Promise.all(samples.map(assertSampleRulesAsync))
console.log(`code-rules-test: ${samples.length} samples passed`)
